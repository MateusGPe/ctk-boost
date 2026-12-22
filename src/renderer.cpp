#include "ctk_boost/renderer.hpp"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstring>
#include <limits>

namespace ctk_boost {

namespace {

std::atomic<uint64_t> g_render_count{0};
std::atomic<uint64_t> g_realloc_count{0};
std::atomic<uint64_t> g_total_raster_ns{0};
std::atomic<uint64_t> g_blit_count{0};
std::atomic<uint64_t> g_total_blit_ns{0};

constexpr int kSmallAlign = 32;
constexpr int kLargeAlign = 64;
constexpr int kSmallThreshold = 256;
constexpr int kHugeThreshold = 1024;
constexpr int kShrinkHysteresisFrames = 8;
constexpr size_t kMaxBufferBytes = 1024ull * 1024ull * 1024ull; // 1 GiB safety cap

inline bool align_up_checked(int value, int alignment, int& out) noexcept {
    const int64_t v = static_cast<int64_t>(value);
    const int64_t a = static_cast<int64_t>(alignment);
    const int64_t aligned = ((v + a - 1) / a) * a;
    if (aligned <= 0 || aligned > std::numeric_limits<int>::max()) {
        return false;
    }
    out = static_cast<int>(aligned);
    return true;
}

inline bool calc_target_capacity(int needed, int current_cap, int& out) noexcept {
    if (needed <= current_cap) {
        out = current_cap;
        return true;
    }
    if (needed <= kSmallThreshold) {
        return align_up_checked(needed, kSmallAlign, out);
    }
    if (needed > kHugeThreshold) {
        return align_up_checked(needed, kLargeAlign, out);
    }
    return align_up_checked(needed + needed / 4, kLargeAlign, out);
}

inline bool calc_shrink_capacity(int needed, int& out) noexcept {
    if (needed <= kSmallThreshold) {
        return align_up_checked(needed, kSmallAlign, out);
    }
    if (needed > kHugeThreshold) {
        return align_up_checked(needed, kLargeAlign, out);
    }
    return align_up_checked(needed + needed / 4, kLargeAlign, out);
}

inline bool should_shrink_axis(int needed, int current_cap) noexcept {
    const int64_t threshold = static_cast<int64_t>(needed) * 2 + 128;
    return current_cap > kSmallThreshold && threshold < static_cast<int64_t>(current_cap);
}

inline double safe_scale(double s) noexcept {
    return (std::isfinite(s) && s > 0.0) ? s : 1.0;
}

inline double clamp01(double v) noexcept {
    return std::clamp(std::isfinite(v) ? v : 0.0, 0.0, 1.0);
}

inline CornerRadii clamp_radii(CornerRadii r, double w, double h) noexcept {
    const double max_r = std::max(0.0, std::min(w, h) * 0.5);
    return CornerRadii{
        std::clamp(std::isfinite(r.top_left) ? r.top_left : 0.0, 0.0, max_r),
        std::clamp(std::isfinite(r.top_right) ? r.top_right : 0.0, 0.0, max_r),
        std::clamp(std::isfinite(r.bottom_right) ? r.bottom_right : 0.0, 0.0, max_r),
        std::clamp(std::isfinite(r.bottom_left) ? r.bottom_left : 0.0, 0.0, max_r),
    };
}

// Pack Color into little-endian PRGB32 [B, G, R, A] word
inline uint32_t pack_bgra(uint8_t r, uint8_t g, uint8_t b, uint8_t a) noexcept {
    return static_cast<uint32_t>(b) |
           (static_cast<uint32_t>(g) << 8) |
           (static_cast<uint32_t>(r) << 16) |
           (static_cast<uint32_t>(a) << 24);
}

inline uint32_t pack_premul_bgra(const Color& c) noexcept {
    if (c.a == 255) {
        return pack_bgra(c.r, c.g, c.b, 255);
    }
    if (c.a == 0) {
        return 0u;
    }
    const uint32_t a = c.a;
    const uint8_t r = static_cast<uint8_t>((c.r * a + 127u) / 255u);
    const uint8_t g = static_cast<uint8_t>((c.g * a + 127u) / 255u);
    const uint8_t b = static_cast<uint8_t>((c.b * a + 127u) / 255u);
    return pack_bgra(r, g, b, c.a);
}

inline uint32_t pack_straight_bgra(const Color& c) noexcept {
    return pack_bgra(c.r, c.g, c.b, c.a);
}

inline void fill_span_u32(uint32_t* dst, int count, uint32_t word) noexcept {
    std::fill_n(dst, count, word);
}

// Signed distance to axis-aligned rounded rectangle [x, x+w] x [y, y+h]
inline double sdf_rounded_rect(
    double px, double py,
    double x, double y, double w, double h,
    CornerRadii r
) noexcept {
    const double hw = w * 0.5;
    const double hh = h * 0.5;
    const double dx = px - (x + hw);
    const double dy = py - (y + hh);
    const double rad = (dy < 0.0)
        ? ((dx < 0.0) ? r.top_left : r.top_right)
        : ((dx < 0.0) ? r.bottom_left : r.bottom_right);
    const double qx = std::abs(dx) - hw + rad;
    const double qy = std::abs(dy) - hh + rad;
    const double mx = (qx > 0.0) ? qx : 0.0;
    const double my = (qy > 0.0) ? qy : 0.0;
    const double outside = std::sqrt(mx * mx + my * my);
    const double inside = std::min(std::max(qx, qy), 0.0);
    return outside + inside - rad;
}

// Premultiplied source-over blend of `src` (with extra coverage `cov`) onto premultiplied `dst`
inline void blend_over_premul(
    double& dr, double& dg, double& db, double& da,
    const Color& src, double cov
) noexcept {
    const double sa = (src.a / 255.0) * cov;
    if (sa <= 0.0) return;
    const double sr = (src.r / 255.0) * sa;
    const double sg = (src.g / 255.0) * sa;
    const double sb = (src.b / 255.0) * sa;
    const double inv = 1.0 - sa;
    dr = sr + dr * inv;
    dg = sg + dg * inv;
    db = sb + db * inv;
    da = sa + da * inv;
}

inline uint32_t encode_pixel(double pr, double pg, double pb, double pa, bool straight) noexcept {
    if (pa <= 0.0) return 0u;
    double r = pr, g = pg, b = pb;
    if (straight && pa < 1.0) {
        r /= pa;
        g /= pa;
        b /= pa;
    }
    auto to_u8 = [](double v) noexcept -> uint8_t {
        return static_cast<uint8_t>(std::clamp(static_cast<int>(v * 255.0 + 0.5), 0, 255));
    };
    return pack_bgra(to_u8(r), to_u8(g), to_u8(b), to_u8(pa));
}

inline void decode_pixel_premul(uint32_t word, double& r, double& g, double& b, double& a) noexcept {
    b = (word & 0xFFu) / 255.0;
    g = ((word >> 8) & 0xFFu) / 255.0;
    r = ((word >> 16) & 0xFFu) / 255.0;
    a = ((word >> 24) & 0xFFu) / 255.0;
}

void write_bg_rect(
    uint8_t* data, int stride, int width, int height,
    const Color& bg_color, bool straight,
    bool has_bg_corners,
    const Color& tl, const Color& tr, const Color& br, const Color& bl
) noexcept {
    const uint32_t bg_word = straight ? pack_straight_bgra(bg_color) : pack_premul_bgra(bg_color);
    if (!has_bg_corners) {
        if (bg_word == 0u) {
            for (int y = 0; y < height; ++y) {
                std::memset(data + static_cast<size_t>(y) * static_cast<size_t>(stride), 0, static_cast<size_t>(width) * 4);
            }
        } else {
            for (int y = 0; y < height; ++y) {
                auto* row = reinterpret_cast<uint32_t*>(data + static_cast<size_t>(y) * static_cast<size_t>(stride));
                fill_span_u32(row, width, bg_word);
            }
        }
        return;
    }

    const int hw = width / 2;
    const int hh = height / 2;
    const uint32_t w_tl = (tl.a > 0) ? (straight ? pack_straight_bgra(tl) : pack_premul_bgra(tl)) : bg_word;
    const uint32_t w_tr = (tr.a > 0) ? (straight ? pack_straight_bgra(tr) : pack_premul_bgra(tr)) : bg_word;
    const uint32_t w_br = (br.a > 0) ? (straight ? pack_straight_bgra(br) : pack_premul_bgra(br)) : bg_word;
    const uint32_t w_bl = (bl.a > 0) ? (straight ? pack_straight_bgra(bl) : pack_premul_bgra(bl)) : bg_word;

    for (int y = 0; y < height; ++y) {
        auto* row = reinterpret_cast<uint32_t*>(data + static_cast<size_t>(y) * static_cast<size_t>(stride));
        const uint32_t wl = (y < hh) ? w_tl : w_bl;
        const uint32_t wr = (y < hh) ? w_tr : w_br;
        fill_span_u32(row, hw, wl);
        fill_span_u32(row + hw, width - hw, wr);
    }
}

void draw_rounded_box_over(
    uint8_t* data, int stride, int buf_w, int buf_h,
    double x, double y, double w, double h,
    CornerRadii outer_r, double border_w,
    const Color& fill_color, const Color& border_color,
    bool straight,
    int clip_x0 = 0, int clip_y0 = 0, int clip_x1 = -1, int clip_y1 = -1
) noexcept {
    if (w <= 0.0 || h <= 0.0) return;
    if (clip_x1 < 0) clip_x1 = buf_w;
    if (clip_y1 < 0) clip_y1 = buf_h;
    clip_x0 = std::max(0, clip_x0);
    clip_y0 = std::max(0, clip_y0);
    clip_x1 = std::min(buf_w, clip_x1);
    clip_y1 = std::min(buf_h, clip_y1);

    const int x0 = std::max(clip_x0, static_cast<int>(std::floor(x)) - 1);
    const int y0 = std::max(clip_y0, static_cast<int>(std::floor(y)) - 1);
    const int x1 = std::min(clip_x1, static_cast<int>(std::ceil(x + w)) + 1);
    const int y1 = std::min(clip_y1, static_cast<int>(std::ceil(y + h)) + 1);
    if (x0 >= x1 || y0 >= y1) return;

    outer_r = clamp_radii(outer_r, w, h);
    border_w = std::clamp(std::isfinite(border_w) ? border_w : 0.0, 0.0, std::min(w, h) * 0.5);
    const bool has_border = (border_w > 0.0 && border_color.a > 0);
    const bool has_fill = (fill_color.a > 0 && w > 2.0 * border_w && h > 2.0 * border_w);
    if (!has_border && !has_fill) return;

    const double max_top_r = std::max(outer_r.top_left, outer_r.top_right);
    const double max_bot_r = std::max(outer_r.bottom_left, outer_r.bottom_right);
    const double max_left_r = std::max(outer_r.top_left, outer_r.bottom_left);
    const double max_right_r = std::max(outer_r.top_right, outer_r.bottom_right);

    const double solid_fill_y0 = y + std::max(max_top_r, border_w) + 1.0;
    const double solid_fill_y1 = y + h - std::max(max_bot_r, border_w) - 1.0;
    const int fast_x0 = std::max(x0, static_cast<int>(std::ceil(x + std::max(max_left_r, border_w) + 1.0)));
    const int fast_x1 = std::min(x1, static_cast<int>(std::floor(x + w - std::max(max_right_r, border_w) - 1.0)));

    const bool opaque_fill = has_fill && fill_color.a == 255;
    const uint32_t fill_word = opaque_fill ? pack_straight_bgra(fill_color) : 0u;
    const bool opaque_border = has_border && border_color.a == 255;
    const uint32_t border_word = opaque_border ? pack_straight_bgra(border_color) : 0u;

    const double inner_x = x + border_w;
    const double inner_y = y + border_w;
    const double inner_w = w - 2.0 * border_w;
    const double inner_h = h - 2.0 * border_w;
    const CornerRadii inner_r{
        std::max(0.0, outer_r.top_left - border_w),
        std::max(0.0, outer_r.top_right - border_w),
        std::max(0.0, outer_r.bottom_right - border_w),
        std::max(0.0, outer_r.bottom_left - border_w),
    };

    const bool can_fast_fill = (opaque_fill && fast_x0 < fast_x1);

    // Check if sharp border rect can also fast-fill straight middle rows
    const int solid_fill_int_y0 = std::max(y0, static_cast<int>(std::ceil(solid_fill_y0)));
    const int solid_fill_int_y1 = std::min(y1, static_cast<int>(std::floor(solid_fill_y1)));
    const int mid_x0 = std::max(x0, static_cast<int>(std::ceil(x + border_w + 1.0)));
    const int mid_x1 = std::min(x1, static_cast<int>(std::floor(x + w - border_w - 1.0)));

    for (int py = y0; py < y1; ++py) {
        auto* row = reinterpret_cast<uint32_t*>(data + static_cast<size_t>(py) * static_cast<size_t>(stride));
        const double cy = py + 0.5;

        const bool in_flat_y = (cy >= solid_fill_y0 && cy <= solid_fill_y1);
        const int span_x0 = in_flat_y ? mid_x0 : fast_x0;
        const int span_x1 = in_flat_y ? mid_x1 : fast_x1;

        auto shade_range = [&](int sx0, int sx1) noexcept {
            for (int px = sx0; px < sx1; ++px) {
                const double cx = px + 0.5;
                const double d_out = sdf_rounded_rect(cx, cy, x, y, w, h, outer_r);
                const double cov_out = std::clamp(0.5 - d_out, 0.0, 1.0);
                if (cov_out <= 0.0) continue;

                double cov_in = 0.0;
                if (has_border || has_fill) {
                    if (has_border && inner_w > 0.0 && inner_h > 0.0) {
                        const double d_in = sdf_rounded_rect(cx, cy, inner_x, inner_y, inner_w, inner_h, inner_r);
                        cov_in = std::clamp(0.5 - d_in, 0.0, 1.0);
                    } else if (!has_border) {
                        cov_in = cov_out;
                    }
                }

                // Fast-path fully opaque interior pixels
                if (opaque_fill && cov_in >= 1.0) {
                    row[px] = fill_word;
                    continue;
                }
                const double cov_ring = std::max(0.0, cov_out - cov_in);
                if (opaque_border && cov_ring >= 1.0) {
                    row[px] = border_word;
                    continue;
                }

                double dr, dg, db, da;
                decode_pixel_premul(row[px], dr, dg, db, da);
                if (straight && da > 0.0 && da < 1.0) {
                    dr *= da;
                    dg *= da;
                    db *= da;
                }
                if (has_border && cov_ring > 0.0) {
                    blend_over_premul(dr, dg, db, da, border_color, cov_ring);
                }
                if (has_fill && cov_in > 0.0) {
                    blend_over_premul(dr, dg, db, da, fill_color, cov_in);
                }
                row[px] = encode_pixel(dr, dg, db, da, straight);
            }
        };

        if (can_fast_fill && py >= solid_fill_int_y0 && py < solid_fill_int_y1 && span_x0 < span_x1) {
            shade_range(x0, span_x0);
            fill_span_u32(row + span_x0, span_x1 - span_x0, fill_word);
            shade_range(span_x1, x1);
        } else if (can_fast_fill && fast_x0 < fast_x1 && cy >= inner_y + 1.0 && cy <= inner_y + inner_h - 1.0) {
            shade_range(x0, fast_x0);
            fill_span_u32(row + fast_x0, fast_x1 - fast_x0, fill_word);
            shade_range(fast_x1, x1);
        } else {
            shade_range(x0, x1);
        }
    }
}

void draw_rounded_fill_over(
    uint8_t* data, int stride, int buf_w, int buf_h,
    double x, double y, double w, double h,
    double radius, const Color& fill_color, bool straight
) noexcept {
    draw_rounded_box_over(
        data, stride, buf_w, buf_h,
        x, y, w, h,
        CornerRadii::uniform(radius), 0.0,
        fill_color, Color{0, 0, 0, 0},
        straight
    );
}

} // namespace

Renderer::~Renderer() = default;

GlobalRenderStats Renderer::get_global_stats() noexcept {
    return GlobalRenderStats{
        g_render_count.load(std::memory_order_relaxed),
        g_realloc_count.load(std::memory_order_relaxed),
        g_total_raster_ns.load(std::memory_order_relaxed),
        g_blit_count.load(std::memory_order_relaxed),
        g_total_blit_ns.load(std::memory_order_relaxed),
    };
}

void Renderer::reset_global_stats() noexcept {
    g_render_count.store(0, std::memory_order_relaxed);
    g_realloc_count.store(0, std::memory_order_relaxed);
    g_total_raster_ns.store(0, std::memory_order_relaxed);
    g_blit_count.store(0, std::memory_order_relaxed);
    g_total_blit_ns.store(0, std::memory_order_relaxed);
}

void Renderer::record_blit_ns(uint64_t ns) noexcept {
    g_blit_count.fetch_add(1, std::memory_order_relaxed);
    g_total_blit_ns.fetch_add(ns, std::memory_order_relaxed);
}

bool Renderer::prepare_surface(int width, int height, const Color& bg_color) {
    if (width <= 0 || height <= 0) {
        return false;
    }

    render_start_ = std::chrono::steady_clock::now();

    bool need_realloc = (!pixel_data_ || width > cap_width_ || height > cap_height_);
    int new_cap_w = cap_width_;
    int new_cap_h = cap_height_;

    if (need_realloc) {
        if (width > cap_width_ && !calc_target_capacity(width, cap_width_, new_cap_w)) {
            return false;
        }
        if (height > cap_height_ && !calc_target_capacity(height, cap_height_, new_cap_h)) {
            return false;
        }
        shrink_streak_ = 0;
    } else if (should_shrink_axis(width, cap_width_) || should_shrink_axis(height, cap_height_)) {
        ++shrink_streak_;
        if (shrink_streak_ >= kShrinkHysteresisFrames) {
            if (should_shrink_axis(width, cap_width_)) {
                if (!calc_shrink_capacity(width, new_cap_w)) return false;
            }
            if (should_shrink_axis(height, cap_height_)) {
                if (!calc_shrink_capacity(height, new_cap_h)) return false;
            }
            need_realloc = (new_cap_w < cap_width_ || new_cap_h < cap_height_);
            shrink_streak_ = 0;
        }
    } else {
        shrink_streak_ = 0;
    }

    if (need_realloc) {
        const int64_t new_stride_i64 = static_cast<int64_t>(new_cap_w) * 4;
        if (new_stride_i64 <= 0 || new_stride_i64 > std::numeric_limits<int>::max()) {
            return false;
        }
        const size_t new_stride = static_cast<size_t>(new_stride_i64);
        const size_t max_bytes = std::min(buffer_.max_size(), kMaxBufferBytes);
        if (static_cast<size_t>(new_cap_h) > max_bytes / new_stride) {
            return false;
        }
        const size_t total_bytes = new_stride * static_cast<size_t>(new_cap_h);
        buffer_.resize(total_bytes);
        pixel_data_ = buffer_.data();
        cap_width_ = new_cap_w;
        cap_height_ = new_cap_h;
        stride_ = static_cast<int>(new_stride);
        ++realloc_count_;
        g_realloc_count.fetch_add(1, std::memory_order_relaxed);
    }

    width_ = width;
    height_ = height;
    (void)bg_color;
    return true;
}

void Renderer::finish_surface(bool /*unpremultiply_alpha*/) {
    const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now() - render_start_
    ).count();
    const uint64_t ns = elapsed > 0 ? static_cast<uint64_t>(elapsed) : 0;
    last_raster_ns_ = ns;
    total_raster_ns_ += ns;
    ++render_count_;
    g_render_count.fetch_add(1, std::memory_order_relaxed);
    g_total_raster_ns.fetch_add(ns, std::memory_order_relaxed);
}

bool Renderer::render_rounded_rect(const RoundedRectParams& params) {
    if (!prepare_surface(params.width, params.height, params.bg_color)) {
        return false;
    }

    const bool straight = params.unpremultiply_alpha;
    write_bg_rect(
        pixel_data_, stride_, width_, height_,
        params.bg_color, straight,
        params.has_bg_corners,
        params.bg_corner_tl, params.bg_corner_tr, params.bg_corner_br, params.bg_corner_bl
    );

    const double scale = safe_scale(params.scale);
    const CornerRadii outer_radii{
        params.radii.top_left * scale,
        params.radii.top_right * scale,
        params.radii.bottom_right * scale,
        params.radii.bottom_left * scale,
    };
    const double border_w = std::isfinite(params.border_width) ? params.border_width * scale : 0.0;

    draw_rounded_box_over(
        pixel_data_, stride_, width_, height_,
        0.0, 0.0, static_cast<double>(width_), static_cast<double>(height_),
        outer_radii, border_w,
        params.fill_color, params.border_color,
        straight
    );

    finish_surface(straight);
    return true;
}

bool Renderer::render_rounded_rect_corner(
    int size,
    int corner_index,
    double radius,
    double border_width,
    const Color& fill_color,
    const Color& border_color,
    const Color& bg_color,
    double scale,
    bool unpremultiply_alpha
) {
    if (size <= 0 || corner_index < 0 || corner_index > 3) {
        return false;
    }
    if (!prepare_surface(size, size, bg_color)) {
        return false;
    }

    const bool straight = unpremultiply_alpha;
    write_bg_rect(
        pixel_data_, stride_, width_, height_,
        bg_color, straight,
        false, bg_color, bg_color, bg_color, bg_color
    );

    const double s = safe_scale(scale);
    const double r = std::max(0.0, std::isfinite(radius) ? radius * s : 0.0);
    const double bw = std::max(0.0, std::isfinite(border_width) ? border_width * s : 0.0);
    const double virtual_dim = std::max(static_cast<double>(size) * 2.0 + 4.0, r * 2.0 + 4.0);
    double vx = 0.0;
    double vy = 0.0;
    switch (corner_index) {
        case 0: vx = 0.0; vy = 0.0; break;                                   // TL
        case 1: vx = static_cast<double>(size) - virtual_dim; vy = 0.0; break; // TR
        case 2: vx = static_cast<double>(size) - virtual_dim; vy = static_cast<double>(size) - virtual_dim; break; // BR
        case 3: vx = 0.0; vy = static_cast<double>(size) - virtual_dim; break; // BL
        default: break;
    }

    draw_rounded_box_over(
        pixel_data_, stride_, width_, height_,
        vx, vy, virtual_dim, virtual_dim,
        CornerRadii::uniform(r), bw,
        fill_color, border_color,
        straight,
        0, 0, size, size
    );

    finish_surface(straight);
    return true;
}

bool Renderer::render_progress_bar(const ProgressBarParams& params) {
    if (!prepare_surface(params.width, params.height, params.bg_color)) {
        return false;
    }

    const bool straight = params.unpremultiply_alpha;
    write_bg_rect(
        pixel_data_, stride_, width_, height_,
        params.bg_color, straight,
        false, params.bg_color, params.bg_color, params.bg_color, params.bg_color
    );

    const double scale = safe_scale(params.scale);
    const double w = static_cast<double>(width_);
    const double h = static_cast<double>(height_);
    const double r = std::max(0.0, std::min(params.corner_radius * scale, std::min(w, h) * 0.5));
    const double bw = std::clamp(
        std::isfinite(params.border_width) ? params.border_width * scale : 0.0,
        0.0,
        std::min(w, h) * 0.5
    );

    draw_rounded_box_over(
        pixel_data_, stride_, width_, height_,
        0.0, 0.0, w, h,
        CornerRadii::uniform(r), bw,
        params.fill_color, params.border_color,
        straight
    );

    const double inner_w = w - 2.0 * bw;
    const double inner_h = h - 2.0 * bw;
    const double inner_r = std::max(0.0, r - bw);
    const double v1 = clamp01(std::min(params.progress_value_1, params.progress_value_2));
    const double v2 = clamp01(std::max(params.progress_value_1, params.progress_value_2));

    if (inner_w > 0.0 && inner_h > 0.0 && params.progress_color.a > 0) {
        double px = bw;
        double py = bw;
        double pw = inner_w;
        double ph = inner_h;

        if (params.vertical) {
            const double cap_r = std::min(inner_r, inner_h * 0.5);
            const double travel = std::max(0.0, inner_h - 2.0 * cap_r);
            const double start_frac = params.reverse ? v1 : (1.0 - v2);
            const double end_frac = params.reverse ? v2 : (1.0 - v1);
            py = bw + start_frac * travel;
            ph = 2.0 * cap_r + (end_frac - start_frac) * travel;
        } else {
            const double cap_r = std::min(inner_r, inner_w * 0.5);
            const double travel = std::max(0.0, inner_w - 2.0 * cap_r);
            const double start_frac = params.reverse ? (1.0 - v2) : v1;
            const double end_frac = params.reverse ? (1.0 - v1) : v2;
            px = bw + start_frac * travel;
            pw = 2.0 * cap_r + (end_frac - start_frac) * travel;
        }

        if (pw > 0.0 && ph > 0.0) {
            const double pr = std::min(inner_r, std::min(pw, ph) * 0.5);
            draw_rounded_fill_over(
                pixel_data_, stride_, width_, height_,
                px, py, pw, ph, pr, params.progress_color, straight
            );
        }
    }

    finish_surface(straight);
    return true;
}

bool Renderer::render_slider(const SliderParams& params) {
    if (!prepare_surface(params.width, params.height, params.bg_color)) {
        return false;
    }

    const bool straight = params.unpremultiply_alpha;
    write_bg_rect(
        pixel_data_, stride_, width_, height_,
        params.bg_color, straight,
        false, params.bg_color, params.bg_color, params.bg_color, params.bg_color
    );

    const double scale = safe_scale(params.scale);
    const double w = static_cast<double>(width_);
    const double h = static_cast<double>(height_);
    const double r = std::max(0.0, std::min(params.corner_radius * scale, std::min(w, h) * 0.5));
    const double bw = std::clamp(
        std::isfinite(params.border_width) ? params.border_width * scale : 0.0,
        0.0,
        std::min(w, h) * 0.5
    );
    const double btn_len = std::max(0.0, std::isfinite(params.button_length) ? params.button_length * scale : 0.0);
    const double btn_r = std::max(0.0, std::isfinite(params.button_corner_radius) ? params.button_corner_radius * scale : 0.0);
    const double val = clamp01(params.slider_value);

    draw_rounded_box_over(
        pixel_data_, stride_, width_, height_,
        0.0, 0.0, w, h,
        CornerRadii::uniform(r), bw,
        params.fill_color, params.border_color,
        straight
    );

    const double inner_w = w - 2.0 * bw;
    const double inner_h = h - 2.0 * bw;
    const double inner_r = std::max(0.0, r - bw);

    if (params.vertical) {
        if (inner_w > 0.0 && inner_h > 0.0 && params.progress_color.a > 0) {
            const double cap_r = std::min(inner_r, inner_h * 0.5);
            const double travel = std::max(0.0, inner_h - 2.0 * cap_r);
            const double py = bw + (1.0 - val) * travel;
            const double ph = 2.0 * cap_r + val * travel;
            if (ph > 0.0) {
                const double pr = std::min(inner_r, std::min(inner_w, ph) * 0.5);
                draw_rounded_fill_over(
                    pixel_data_, stride_, width_, height_,
                    bw, py, inner_w, ph, pr, params.progress_color, straight
                );
            }
        }
        if (params.button_color.a > 0) {
            const double br = std::min(btn_r, std::min(w, h) * 0.5);
            const double clamped_len = std::min(btn_len, std::max(0.0, h - 2.0 * br));
            const double thumb_h = clamped_len + 2.0 * br;
            const double slider_y = r + clamped_len * 0.5 + std::max(0.0, h - 2.0 * r - clamped_len) * (1.0 - val);
            const double thumb_y = slider_y - thumb_h * 0.5;
            if (thumb_h > 0.0) {
                draw_rounded_fill_over(
                    pixel_data_, stride_, width_, height_,
                    0.0, thumb_y, w, thumb_h, br, params.button_color, straight
                );
            }
        }
    } else {
        if (inner_w > 0.0 && inner_h > 0.0 && params.progress_color.a > 0) {
            const double cap_r = std::min(inner_r, inner_w * 0.5);
            const double travel = std::max(0.0, inner_w - 2.0 * cap_r);
            const double pw = 2.0 * cap_r + val * travel;
            if (pw > 0.0) {
                const double pr = std::min(inner_r, std::min(pw, inner_h) * 0.5);
                draw_rounded_fill_over(
                    pixel_data_, stride_, width_, height_,
                    bw, bw, pw, inner_h, pr, params.progress_color, straight
                );
            }
        }
        if (params.button_color.a > 0) {
            const double br = std::min(btn_r, std::min(w, h) * 0.5);
            const double clamped_len = std::min(btn_len, std::max(0.0, w - 2.0 * br));
            const double thumb_w = clamped_len + 2.0 * br;
            const double slider_x = r + clamped_len * 0.5 + std::max(0.0, w - 2.0 * r - clamped_len) * val;
            const double thumb_x = slider_x - thumb_w * 0.5;
            if (thumb_w > 0.0) {
                draw_rounded_fill_over(
                    pixel_data_, stride_, width_, height_,
                    thumb_x, 0.0, thumb_w, h, br, params.button_color, straight
                );
            }
        }
    }

    finish_surface(straight);
    return true;
}

bool Renderer::render_scrollbar(const ScrollbarParams& params) {
    if (!prepare_surface(params.width, params.height, params.bg_color)) {
        return false;
    }

    const bool straight = params.unpremultiply_alpha;
    write_bg_rect(
        pixel_data_, stride_, width_, height_,
        params.bg_color, straight,
        false, params.bg_color, params.bg_color, params.bg_color, params.bg_color
    );

    const double scale = safe_scale(params.scale);
    const double w = static_cast<double>(width_);
    const double h = static_cast<double>(height_);
    const double r = std::max(0.0, std::min(params.corner_radius * scale, std::min(w, h) * 0.5));
    const double spacing = std::clamp(
        std::isfinite(params.border_spacing) ? params.border_spacing * scale : 0.0,
        0.0,
        std::min(w, h) * 0.5
    );

    const double start_v = clamp01(std::min(params.start_value, params.end_value));
    const double end_v = clamp01(std::max(params.start_value, params.end_value));
    const double inner_w = w - 2.0 * spacing;
    const double inner_h = h - 2.0 * spacing;
    const double inner_r = std::max(0.0, r - spacing);

    if (inner_w > 0.0 && inner_h > 0.0 && end_v > start_v && params.scrollbar_color.a > 0) {
        double tx = spacing;
        double ty = spacing;
        double tw = inner_w;
        double th = inner_h;

        if (params.vertical) {
            const double travel = std::max(0.0, h - 2.0 * r);
            ty = (r - inner_r) + travel * start_v;
            th = 2.0 * inner_r + travel * (end_v - start_v);
        } else {
            const double travel = std::max(0.0, w - 2.0 * r);
            tx = (r - inner_r) + travel * start_v;
            tw = 2.0 * inner_r + travel * (end_v - start_v);
        }

        if (tw > 0.0 && th > 0.0) {
            const double tr = std::min(inner_r, std::min(tw, th) * 0.5);
            draw_rounded_fill_over(
                pixel_data_, stride_, width_, height_,
                tx, ty, tw, th, tr, params.scrollbar_color, straight
            );
        }
    }

    finish_surface(straight);
    return true;
}

bool Renderer::render_vertical_split_rect(const VerticalSplitRectParams& params) {
    if (!prepare_surface(params.width, params.height, params.bg_color)) {
        return false;
    }

    const bool straight = params.unpremultiply_alpha;
    write_bg_rect(
        pixel_data_, stride_, width_, height_,
        params.bg_color, straight,
        false, params.bg_color, params.bg_color, params.bg_color, params.bg_color
    );

    const double scale = safe_scale(params.scale);
    const double w = static_cast<double>(width_);
    const double h = static_cast<double>(height_);
    const double r = std::max(0.0, std::min(params.corner_radius * scale, std::min(w, h) * 0.5));
    const double bw = std::clamp(
        std::isfinite(params.border_width) ? params.border_width * scale : 0.0,
        0.0,
        std::min(w, h) * 0.5
    );

    const double min_split = std::min(w, r * 2.0);
    const double max_split = std::max(min_split, w - r * 2.0);
    const double split_x = std::clamp(
        std::isfinite(params.left_section_width) ? params.left_section_width * scale : w * 0.5,
        min_split,
        max_split
    );
    const double right_w = w - split_x;
    const int split_px = static_cast<int>(std::round(split_x));

    if (split_x > 0.0) {
        draw_rounded_box_over(
            pixel_data_, stride_, width_, height_,
            0.0, 0.0, split_x + bw, h,
            CornerRadii{r, 0.0, 0.0, r}, bw,
            params.left_fill_color, params.left_border_color,
            straight,
            0, 0, split_px, height_
        );
    }
    if (right_w > 0.0) {
        draw_rounded_box_over(
            pixel_data_, stride_, width_, height_,
            split_x - bw, 0.0, right_w + bw, h,
            CornerRadii{0.0, r, r, 0.0}, bw,
            params.right_fill_color, params.right_border_color,
            straight,
            split_px, 0, width_, height_
        );
    }

    finish_surface(straight);
    return true;
}

} // namespace ctk_boost
