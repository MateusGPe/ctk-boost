#include "ctk_boost/renderer.hpp"

#include <algorithm>
#include <atomic>
#include <cmath>

namespace ctk_boost {

namespace {

std::atomic<uint64_t> g_render_count{0};
std::atomic<uint64_t> g_realloc_count{0};
std::atomic<uint64_t> g_total_raster_ns{0};
std::atomic<uint64_t> g_blit_count{0};
std::atomic<uint64_t> g_total_blit_ns{0};

constexpr double kKappa = 0.5522847498307936; // 4*(sqrt(2)-1)/3
constexpr int kSmallAlign = 32;
constexpr int kLargeAlign = 64;
constexpr int kSmallThreshold = 256;
constexpr int kHugeThreshold = 1024;
constexpr int kShrinkHysteresisFrames = 8;

inline int align_up(int value, int alignment) noexcept {
    return ((value + alignment - 1) / alignment) * alignment;
}

inline int calc_target_capacity(int needed, int current_cap) noexcept {
    if (needed <= current_cap) {
        return current_cap;
    }
    if (needed <= kSmallThreshold) {
        return align_up(needed, kSmallAlign);
    }
    if (needed > kHugeThreshold) {
        // Avoid +25% memory bloat on 2K/4K surfaces while staying 64px-aligned
        return align_up(needed, kLargeAlign);
    }
    const int grown = needed + needed / 4;
    return align_up(grown, kLargeAlign);
}

inline int calc_shrink_capacity(int needed) noexcept {
    if (needed <= kSmallThreshold) {
        return align_up(needed, kSmallAlign);
    }
    if (needed > kHugeThreshold) {
        return align_up(needed, kLargeAlign);
    }
    return align_up(needed + needed / 4, kLargeAlign);
}

inline bool should_shrink_axis(int needed, int current_cap) noexcept {
    return current_cap > kSmallThreshold && needed * 2 + 128 < current_cap;
}

CornerRadii clamp_radii(CornerRadii r, double w, double h) noexcept {
    const double max_r = std::max(0.0, std::min(w, h) * 0.5);
    return CornerRadii{
        std::clamp(std::isfinite(r.top_left) ? r.top_left : 0.0, 0.0, max_r),
        std::clamp(std::isfinite(r.top_right) ? r.top_right : 0.0, 0.0, max_r),
        std::clamp(std::isfinite(r.bottom_right) ? r.bottom_right : 0.0, 0.0, max_r),
        std::clamp(std::isfinite(r.bottom_left) ? r.bottom_left : 0.0, 0.0, max_r),
    };
}

void append_rounded_rect(BLPath& path, double x, double y, double w, double h, CornerRadii r) {
    if (w <= 0.0 || h <= 0.0) return;
    r = clamp_radii(r, w, h);

    const double right = x + w;
    const double bottom = y + h;

    // Fast path for sharp rectangles
    if (r.top_left == 0.0 && r.top_right == 0.0 &&
        r.bottom_right == 0.0 && r.bottom_left == 0.0) {
        path.add_rect(x, y, w, h);
        return;
    }

    path.move_to(x + r.top_left, y);
    path.line_to(right - r.top_right, y);
    if (r.top_right > 0.0) {
        const double c = r.top_right * kKappa;
        path.cubic_to(right - r.top_right + c, y, right, y + r.top_right - c, right, y + r.top_right);
    }

    path.line_to(right, bottom - r.bottom_right);
    if (r.bottom_right > 0.0) {
        const double c = r.bottom_right * kKappa;
        path.cubic_to(right, bottom - r.bottom_right + c, right - r.bottom_right + c, bottom, right - r.bottom_right, bottom);
    }

    path.line_to(x + r.bottom_left, bottom);
    if (r.bottom_left > 0.0) {
        const double c = r.bottom_left * kKappa;
        path.cubic_to(x + r.bottom_left - c, bottom, x, bottom - r.bottom_left + c, x, bottom - r.bottom_left);
    }

    path.line_to(x, y + r.top_left);
    if (r.top_left > 0.0) {
        const double c = r.top_left * kKappa;
        path.cubic_to(x, y + r.top_left - c, x + r.top_left - c, y, x + r.top_left, y);
    }

    path.close();
}

void draw_rounded_border_and_fill(
    BLContext& ctx,
    BLPath& path,
    double x,
    double y,
    double w,
    double h,
    CornerRadii outer_radii,
    double border_w,
    const Color& fill_color,
    const Color& border_color
) {
    if (w <= 0.0 || h <= 0.0) return;
    outer_radii = clamp_radii(outer_radii, w, h);
    border_w = std::clamp(std::isfinite(border_w) ? border_w : 0.0, 0.0, std::min(w, h) * 0.5);

    const double inner_w = w - 2.0 * border_w;
    const double inner_h = h - 2.0 * border_w;
    const CornerRadii inner_radii{
        std::max(0.0, outer_radii.top_left - border_w),
        std::max(0.0, outer_radii.top_right - border_w),
        std::max(0.0, outer_radii.bottom_right - border_w),
        std::max(0.0, outer_radii.bottom_left - border_w),
    };

    if (border_w > 0.0 && border_color.a > 0) {
        path.reset();
        append_rounded_rect(path, x, y, w, h, outer_radii);
        if (inner_w > 0.0 && inner_h > 0.0) {
            append_rounded_rect(path, x + border_w, y + border_w, inner_w, inner_h, inner_radii);
        }
        ctx.set_fill_rule(BL_FILL_RULE_EVEN_ODD);
        ctx.set_fill_style(border_color.to_bl_rgba32());
        ctx.fill_path(path);
        ctx.set_fill_rule(BL_FILL_RULE_NON_ZERO);
    }

    if (inner_w > 0.0 && inner_h > 0.0 && fill_color.a > 0) {
        path.reset();
        append_rounded_rect(path, x + border_w, y + border_w, inner_w, inner_h, inner_radii);
        ctx.set_fill_style(fill_color.to_bl_rgba32());
        ctx.fill_path(path);
    }
}

void unpremultiply_buffer(uint8_t* data, int width, int height, int stride) noexcept {
    if (!data || width <= 0 || height <= 0 || stride <= 0) return;
    for (int y = 0; y < height; ++y) {
        uint8_t* row = data + static_cast<size_t>(y) * static_cast<size_t>(stride);
        for (int x = 0; x < width; ++x) {
            uint8_t* px = row + static_cast<size_t>(x) * 4;
            const uint8_t a = px[3];
            if (a > 0 && a < 255) {
                const uint32_t inv = 255u;
                px[0] = static_cast<uint8_t>(std::min(255u, (static_cast<uint32_t>(px[0]) * inv + a / 2u) / a));
                px[1] = static_cast<uint8_t>(std::min(255u, (static_cast<uint32_t>(px[1]) * inv + a / 2u) / a));
                px[2] = static_cast<uint8_t>(std::min(255u, (static_cast<uint32_t>(px[2]) * inv + a / 2u) / a));
            }
        }
    }
}

double safe_scale(double s) noexcept {
    return (std::isfinite(s) && s > 0.0) ? s : 1.0;
}

double clamp01(double v) noexcept {
    return std::clamp(std::isfinite(v) ? v : 0.0, 0.0, 1.0);
}

} // namespace

Renderer::~Renderer() {
    ctx_.end();
}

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

    // Reuse BLImage / BLContext via bucketed backing capacity with shrink hysteresis
    bool need_realloc = (!pixel_data_ || width > cap_width_ || height > cap_height_);
    int new_cap_w = cap_width_;
    int new_cap_h = cap_height_;

    if (need_realloc) {
        new_cap_w = (width > cap_width_) ? calc_target_capacity(width, cap_width_) : cap_width_;
        new_cap_h = (height > cap_height_) ? calc_target_capacity(height, cap_height_) : cap_height_;
        shrink_streak_ = 0;
    } else if (should_shrink_axis(width, cap_width_) || should_shrink_axis(height, cap_height_)) {
        ++shrink_streak_;
        if (shrink_streak_ >= kShrinkHysteresisFrames) {
            new_cap_w = should_shrink_axis(width, cap_width_) ? calc_shrink_capacity(width) : cap_width_;
            new_cap_h = should_shrink_axis(height, cap_height_) ? calc_shrink_capacity(height) : cap_height_;
            need_realloc = (new_cap_w < cap_width_ || new_cap_h < cap_height_);
            shrink_streak_ = 0;
        }
    } else {
        shrink_streak_ = 0;
    }

    if (need_realloc) {
        ctx_.end();
        if (image_.create(new_cap_w, new_cap_h, BL_FORMAT_PRGB32) != BL_SUCCESS) {
            pixel_data_ = nullptr;
            width_ = 0;
            height_ = 0;
            cap_width_ = 0;
            cap_height_ = 0;
            stride_ = 0;
            return false;
        }
        ++realloc_count_;
        g_realloc_count.fetch_add(1, std::memory_order_relaxed);
        if (ctx_.begin(image_) != BL_SUCCESS) {
            pixel_data_ = nullptr;
            width_ = 0;
            height_ = 0;
            cap_width_ = 0;
            cap_height_ = 0;
            stride_ = 0;
            return false;
        }
        BLImageData img_data{};
        image_.get_data(&img_data);
        pixel_data_ = static_cast<uint8_t*>(img_data.pixel_data);
        cap_width_ = new_cap_w;
        cap_height_ = new_cap_h;
        stride_ = static_cast<int>(img_data.stride);
    }

    width_ = width;
    height_ = height;

    // Clear only the logical region using SRC_COPY so transparent bg resets alpha cleanly
    ctx_.set_comp_op(BL_COMP_OP_SRC_COPY);
    ctx_.set_fill_style(bg_color.to_bl_rgba32());
    ctx_.fill_rect(0.0, 0.0, static_cast<double>(width_), static_cast<double>(height_));
    ctx_.set_comp_op(BL_COMP_OP_SRC_OVER);
    ctx_.set_fill_rule(BL_FILL_RULE_NON_ZERO);
    return true;
}

void Renderer::finish_surface(bool unpremultiply_alpha) {
    ctx_.flush(BL_CONTEXT_FLUSH_SYNC);
    if (unpremultiply_alpha) {
        unpremultiply_buffer(pixel_data_, width_, height_, stride_);
    }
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

    const double scale = safe_scale(params.scale);
    const double w = static_cast<double>(width_);
    const double h = static_cast<double>(height_);

    if (params.has_bg_corners) {
        const double hw = w * 0.5;
        const double hh = h * 0.5;
        ctx_.set_comp_op(BL_COMP_OP_SRC_COPY);
        if (params.bg_corner_tl.a > 0) {
            ctx_.set_fill_style(params.bg_corner_tl.to_bl_rgba32());
            ctx_.fill_rect(0.0, 0.0, hw, hh);
        }
        if (params.bg_corner_tr.a > 0) {
            ctx_.set_fill_style(params.bg_corner_tr.to_bl_rgba32());
            ctx_.fill_rect(hw, 0.0, w - hw, hh);
        }
        if (params.bg_corner_br.a > 0) {
            ctx_.set_fill_style(params.bg_corner_br.to_bl_rgba32());
            ctx_.fill_rect(hw, hh, w - hw, h - hh);
        }
        if (params.bg_corner_bl.a > 0) {
            ctx_.set_fill_style(params.bg_corner_bl.to_bl_rgba32());
            ctx_.fill_rect(0.0, hh, hw, h - hh);
        }
        ctx_.set_comp_op(BL_COMP_OP_SRC_OVER);
    }

    const CornerRadii outer_radii{
        params.radii.top_left * scale,
        params.radii.top_right * scale,
        params.radii.bottom_right * scale,
        params.radii.bottom_left * scale,
    };
    const double border_w = std::isfinite(params.border_width) ? params.border_width * scale : 0.0;

    draw_rounded_border_and_fill(
        ctx_, path_, 0.0, 0.0, w, h,
        outer_radii, border_w,
        params.fill_color, params.border_color
    );

    finish_surface(params.unpremultiply_alpha);
    return true;
}

bool Renderer::render_progress_bar(const ProgressBarParams& params) {
    if (!prepare_surface(params.width, params.height, params.bg_color)) {
        return false;
    }

    const double scale = safe_scale(params.scale);
    const double w = static_cast<double>(width_);
    const double h = static_cast<double>(height_);
    const double r = std::max(0.0, std::min(params.corner_radius * scale, std::min(w, h) * 0.5));
    const double bw = std::clamp(
        std::isfinite(params.border_width) ? params.border_width * scale : 0.0,
        0.0,
        std::min(w, h) * 0.5
    );

    // Draw outer border and track
    draw_rounded_border_and_fill(
        ctx_, path_, 0.0, 0.0, w, h,
        CornerRadii::uniform(r), bw,
        params.fill_color, params.border_color
    );

    // Draw progress bar inside the border (matching CustomTkinter DrawEngine cap-aware travel)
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
            path_.reset();
            append_rounded_rect(path_, px, py, pw, ph, CornerRadii::uniform(pr));
            ctx_.set_fill_style(params.progress_color.to_bl_rgba32());
            ctx_.fill_path(path_);
        }
    }

    finish_surface(params.unpremultiply_alpha);
    return true;
}

bool Renderer::render_slider(const SliderParams& params) {
    if (!prepare_surface(params.width, params.height, params.bg_color)) {
        return false;
    }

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

    // Draw full track using full canvas bounding box (matching CustomTkinter DrawEngine)
    draw_rounded_border_and_fill(
        ctx_, path_, 0.0, 0.0, w, h,
        CornerRadii::uniform(r), bw,
        params.fill_color, params.border_color
    );

    const double inner_w = w - 2.0 * bw;
    const double inner_h = h - 2.0 * bw;
    const double inner_r = std::max(0.0, r - bw);

    if (params.vertical) {
        // Progress portion from bottom to slider_value
        if (inner_w > 0.0 && inner_h > 0.0 && params.progress_color.a > 0) {
            const double cap_r = std::min(inner_r, inner_h * 0.5);
            const double travel = std::max(0.0, inner_h - 2.0 * cap_r);
            const double py = bw + (1.0 - val) * travel;
            const double ph = 2.0 * cap_r + val * travel;
            if (ph > 0.0) {
                const double pr = std::min(inner_r, std::min(inner_w, ph) * 0.5);
                path_.reset();
                append_rounded_rect(path_, bw, py, inner_w, ph, CornerRadii::uniform(pr));
                ctx_.set_fill_style(params.progress_color.to_bl_rgba32());
                ctx_.fill_path(path_);
            }
        }

        // Slider thumb (button_length == 0 yields a pill/circle of height 2 * clamped_btn_r)
        if (params.button_color.a > 0) {
            const double br = std::min(btn_r, std::min(w, h) * 0.5);
            const double clamped_len = std::min(btn_len, std::max(0.0, h - 2.0 * br));
            const double thumb_h = clamped_len + 2.0 * br;
            const double slider_y = r + clamped_len * 0.5 + std::max(0.0, h - 2.0 * r - clamped_len) * (1.0 - val);
            const double thumb_y = slider_y - thumb_h * 0.5;
            if (thumb_h > 0.0) {
                path_.reset();
                append_rounded_rect(path_, 0.0, thumb_y, w, thumb_h, CornerRadii::uniform(br));
                ctx_.set_fill_style(params.button_color.to_bl_rgba32());
                ctx_.fill_path(path_);
            }
        }
    } else {
        // Progress portion from left to slider_value
        if (inner_w > 0.0 && inner_h > 0.0 && params.progress_color.a > 0) {
            const double cap_r = std::min(inner_r, inner_w * 0.5);
            const double travel = std::max(0.0, inner_w - 2.0 * cap_r);
            const double pw = 2.0 * cap_r + val * travel;
            if (pw > 0.0) {
                const double pr = std::min(inner_r, std::min(pw, inner_h) * 0.5);
                path_.reset();
                append_rounded_rect(path_, bw, bw, pw, inner_h, CornerRadii::uniform(pr));
                ctx_.set_fill_style(params.progress_color.to_bl_rgba32());
                ctx_.fill_path(path_);
            }
        }

        // Slider thumb (button_length == 0 yields a pill/circle of width 2 * clamped_btn_r)
        if (params.button_color.a > 0) {
            const double br = std::min(btn_r, std::min(w, h) * 0.5);
            const double clamped_len = std::min(btn_len, std::max(0.0, w - 2.0 * br));
            const double thumb_w = clamped_len + 2.0 * br;
            const double slider_x = r + clamped_len * 0.5 + std::max(0.0, w - 2.0 * r - clamped_len) * val;
            const double thumb_x = slider_x - thumb_w * 0.5;
            if (thumb_w > 0.0) {
                path_.reset();
                append_rounded_rect(path_, thumb_x, 0.0, thumb_w, h, CornerRadii::uniform(br));
                ctx_.set_fill_style(params.button_color.to_bl_rgba32());
                ctx_.fill_path(path_);
            }
        }
    }

    finish_surface(params.unpremultiply_alpha);
    return true;
}

bool Renderer::render_scrollbar(const ScrollbarParams& params) {
    if (!prepare_surface(params.width, params.height, params.bg_color)) {
        return false;
    }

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
            path_.reset();
            append_rounded_rect(path_, tx, ty, tw, th, CornerRadii::uniform(tr));
            ctx_.set_fill_style(params.scrollbar_color.to_bl_rgba32());
            ctx_.fill_path(path_);
        }
    }

    finish_surface(params.unpremultiply_alpha);
    return true;
}

bool Renderer::render_vertical_split_rect(const VerticalSplitRectParams& params) {
    if (!prepare_surface(params.width, params.height, params.bg_color)) {
        return false;
    }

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

    // Left section: rounded on left corners only
    const CornerRadii left_outer{r, 0.0, 0.0, r};
    if (split_x > 0.0) {
        // Clip left region so border & fill don't bleed past split_x
        ctx_.save();
        ctx_.clip_to_rect(0.0, 0.0, split_x, h);
        const double inner_w = split_x - bw;
        const double inner_h = h - 2.0 * bw;
        const CornerRadii left_inner{std::max(0.0, r - bw), 0.0, 0.0, std::max(0.0, r - bw)};

        if (bw > 0.0 && params.left_border_color.a > 0) {
            path_.reset();
            append_rounded_rect(path_, 0.0, 0.0, split_x, h, left_outer);
            if (inner_w > 0.0 && inner_h > 0.0) {
                append_rounded_rect(path_, bw, bw, inner_w, inner_h, left_inner);
            }
            ctx_.set_fill_rule(BL_FILL_RULE_EVEN_ODD);
            ctx_.set_fill_style(params.left_border_color.to_bl_rgba32());
            ctx_.fill_path(path_);
            ctx_.set_fill_rule(BL_FILL_RULE_NON_ZERO);
        }
        if (inner_w > 0.0 && inner_h > 0.0 && params.left_fill_color.a > 0) {
            path_.reset();
            append_rounded_rect(path_, bw, bw, inner_w, inner_h, left_inner);
            ctx_.set_fill_style(params.left_fill_color.to_bl_rgba32());
            ctx_.fill_path(path_);
        }
        ctx_.restore();
    }

    // Right section: rounded on right corners only
    const CornerRadii right_outer{0.0, r, r, 0.0};
    if (right_w > 0.0) {
        ctx_.save();
        ctx_.clip_to_rect(split_x, 0.0, right_w, h);
        const double inner_w = right_w - bw;
        const double inner_h = h - 2.0 * bw;
        const CornerRadii right_inner{0.0, std::max(0.0, r - bw), std::max(0.0, r - bw), 0.0};

        if (bw > 0.0 && params.right_border_color.a > 0) {
            path_.reset();
            append_rounded_rect(path_, split_x, 0.0, right_w, h, right_outer);
            if (inner_w > 0.0 && inner_h > 0.0) {
                append_rounded_rect(path_, split_x, bw, inner_w, inner_h, right_inner);
            }
            ctx_.set_fill_rule(BL_FILL_RULE_EVEN_ODD);
            ctx_.set_fill_style(params.right_border_color.to_bl_rgba32());
            ctx_.fill_path(path_);
            ctx_.set_fill_rule(BL_FILL_RULE_NON_ZERO);
        }
        if (inner_w > 0.0 && inner_h > 0.0 && params.right_fill_color.a > 0) {
            path_.reset();
            append_rounded_rect(path_, split_x, bw, inner_w, inner_h, right_inner);
            ctx_.set_fill_style(params.right_fill_color.to_bl_rgba32());
            ctx_.fill_path(path_);
        }
        ctx_.restore();
    }

    finish_surface(params.unpremultiply_alpha);
    return true;
}

} // namespace ctk_boost
