#pragma once

#include "ctk_boost/color.hpp"
#include <algorithm>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace ctk_boost {

struct CornerRadii {
    double top_left = 0.0;
    double top_right = 0.0;
    double bottom_right = 0.0;
    double bottom_left = 0.0;

    static constexpr CornerRadii uniform(double r) noexcept {
        return CornerRadii{r, r, r, r};
    }
};

struct RoundedRectParams {
    int width = 0;
    int height = 0;
    CornerRadii radii{};
    double border_width = 0.0;
    double scale = 1.0;
    Color fill_color{0, 0, 0, 255};
    Color border_color{0, 0, 0, 255};
    Color bg_color{0, 0, 0, 0};
    bool has_bg_corners = false;
    Color bg_corner_tl{0, 0, 0, 0};
    Color bg_corner_tr{0, 0, 0, 0};
    Color bg_corner_br{0, 0, 0, 0};
    Color bg_corner_bl{0, 0, 0, 0};
    bool unpremultiply_alpha = false;
};

struct ProgressBarParams {
    int width = 0;
    int height = 0;
    double corner_radius = 0.0;
    double border_width = 0.0;
    double progress_value_1 = 0.0;
    double progress_value_2 = 0.0;
    bool vertical = false;       // true for "n"/"s", false for "w"/"e"
    bool reverse = false;        // true for "e" (right->left) or "n" (top->bottom)
    double scale = 1.0;
    Color fill_color{0, 0, 0, 255};
    Color border_color{0, 0, 0, 255};
    Color progress_color{0, 120, 215, 255};
    Color bg_color{0, 0, 0, 0};
    bool unpremultiply_alpha = false;
};

struct SliderParams {
    int width = 0;
    int height = 0;
    double corner_radius = 0.0;
    double border_width = 0.0;
    double button_length = 0.0;
    double button_corner_radius = 0.0;
    double slider_value = 0.0;
    bool vertical = false;
    double scale = 1.0;
    Color fill_color{0, 0, 0, 255};
    Color border_color{0, 0, 0, 255};
    Color progress_color{0, 120, 215, 255};
    Color button_color{255, 255, 255, 255};
    Color bg_color{0, 0, 0, 0};
    bool unpremultiply_alpha = false;
};

struct ScrollbarParams {
    int width = 0;
    int height = 0;
    double corner_radius = 0.0;
    double border_spacing = 0.0;
    double start_value = 0.0;
    double end_value = 1.0;
    bool vertical = true;
    double scale = 1.0;
    Color scrollbar_color{128, 128, 128, 255};
    Color border_color{0, 0, 0, 0};
    Color bg_color{0, 0, 0, 0};
    bool unpremultiply_alpha = false;
};

struct VerticalSplitRectParams {
    int width = 0;
    int height = 0;
    double corner_radius = 0.0;
    double border_width = 0.0;
    double left_section_width = 0.0;
    double scale = 1.0;
    Color left_fill_color{0, 0, 0, 255};
    Color left_border_color{0, 0, 0, 255};
    Color right_fill_color{0, 0, 0, 255};
    Color right_border_color{0, 0, 0, 255};
    Color bg_color{0, 0, 0, 0};
    bool unpremultiply_alpha = false;
};

struct GlobalRenderStats {
    uint64_t render_count = 0;
    uint64_t realloc_count = 0;
    uint64_t total_raster_ns = 0;
    uint64_t blit_count = 0;
    uint64_t total_blit_ns = 0;
};

class Renderer {
public:
    Renderer() = default;
    ~Renderer();

    Renderer(const Renderer&) = delete;
    Renderer& operator=(const Renderer&) = delete;
    Renderer(Renderer&&) = delete;
    Renderer& operator=(Renderer&&) = delete;

    bool render_rounded_rect(const RoundedRectParams& params);
    bool render_rounded_rect_corner(
        int size,
        int corner_index, // 0=TL, 1=TR, 2=BR, 3=BL
        double radius,
        double border_width,
        const Color& fill_color,
        const Color& border_color,
        const Color& bg_color,
        double scale = 1.0,
        bool unpremultiply_alpha = false
    );
    bool render_progress_bar(const ProgressBarParams& params);
    bool render_slider(const SliderParams& params);
    bool render_scrollbar(const ScrollbarParams& params);
    bool render_vertical_split_rect(const VerticalSplitRectParams& params);

    void set_logical_size(int width, int height) noexcept {
        width_ = std::clamp(width, 0, cap_width_);
        height_ = std::clamp(height, 0, cap_height_);
    }

    const uint8_t* data() const noexcept { return pixel_data_; }
    int width() const noexcept { return width_; }
    int height() const noexcept { return height_; }
    int cap_width() const noexcept { return cap_width_; }
    int cap_height() const noexcept { return cap_height_; }
    int stride() const noexcept { return stride_; }
    size_t byte_size() const noexcept {
        return (stride_ > 0 && height_ > 0)
            ? static_cast<size_t>(stride_) * static_cast<size_t>(height_)
            : 0;
    }

    uint64_t render_count() const noexcept { return render_count_; }
    uint64_t realloc_count() const noexcept { return realloc_count_; }
    uint64_t last_raster_ns() const noexcept { return last_raster_ns_; }
    uint64_t total_raster_ns() const noexcept { return total_raster_ns_; }
    void reset_stats() noexcept {
        render_count_ = 0;
        realloc_count_ = 0;
        last_raster_ns_ = 0;
        total_raster_ns_ = 0;
    }

    static GlobalRenderStats get_global_stats() noexcept;
    static void reset_global_stats() noexcept;
    static void record_blit_ns(uint64_t ns) noexcept;

private:
    bool prepare_surface(int width, int height, const Color& bg_color);
    void finish_surface(bool unpremultiply_alpha);

    std::vector<uint8_t> buffer_;
    uint8_t* pixel_data_ = nullptr;
    int width_ = 0;
    int height_ = 0;
    int cap_width_ = 0;
    int cap_height_ = 0;
    int shrink_streak_ = 0;
    int stride_ = 0;
    std::chrono::steady_clock::time_point render_start_{};
    uint64_t render_count_ = 0;
    uint64_t realloc_count_ = 0;
    uint64_t last_raster_ns_ = 0;
    uint64_t total_raster_ns_ = 0;
};

} // namespace ctk_boost
