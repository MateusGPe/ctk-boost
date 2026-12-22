#include "ctk_boost/color.hpp"
#include "ctk_boost/renderer.hpp"

#include <fuzzer/FuzzedDataProvider.h>

#include <algorithm>
#include <cassert>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <string>

namespace {

using ctk_boost::Color;
using ctk_boost::CornerRadii;
using ctk_boost::ProgressBarParams;
using ctk_boost::Renderer;
using ctk_boost::RoundedRectParams;
using ctk_boost::ScrollbarParams;
using ctk_boost::SliderParams;
using ctk_boost::VerticalSplitRectParams;

Color consume_color(FuzzedDataProvider& fdp) {
    return Color{
        fdp.ConsumeIntegral<uint8_t>(),
        fdp.ConsumeIntegral<uint8_t>(),
        fdp.ConsumeIntegral<uint8_t>(),
        fdp.ConsumeIntegral<uint8_t>(),
    };
}

double consume_geom(FuzzedDataProvider& fdp, double max_abs = 256.0) {
    if (fdp.ConsumeBool()) {
        return fdp.ConsumeFloatingPointInRange<double>(-16.0, max_abs);
    }
    const int pick = fdp.ConsumeIntegralInRange<int>(0, 4);
    switch (pick) {
        case 0: return 0.0;
        case 1: return 1.0;
        case 2: return std::numeric_limits<double>::quiet_NaN();
        case 3: return std::numeric_limits<double>::infinity();
        default: return -std::numeric_limits<double>::infinity();
    }
}

void assert_buffer_invariants(const Renderer& r) {
    if (r.width() > 0 && r.height() > 0 && r.data() != nullptr) {
        assert(r.width() <= r.cap_width());
        assert(r.height() <= r.cap_height());
        assert(r.stride() >= r.width() * 4);
        assert(r.byte_size() == static_cast<size_t>(r.stride()) * static_cast<size_t>(r.height()));
    }
}

} // namespace

extern "C" int LLVMFuzzerTestOneInput(const uint8_t* data, size_t size) {
    FuzzedDataProvider fdp(data, size);
    Renderer renderer;

    const int ops = fdp.ConsumeIntegralInRange<int>(1, 12);
    for (int i = 0; i < ops && fdp.remaining_bytes() > 0; ++i) {
        const uint8_t op = fdp.ConsumeIntegralInRange<uint8_t>(0, 6);

        // Keep viewport dimensions bounded in fuzzing to avoid OOM killing the fuzzer
        // while still exercising 0x0, 1x1, negative, and medium/large resize sequences.
        const int w = fdp.ConsumeIntegralInRange<int>(-8, 320);
        const int h = fdp.ConsumeIntegralInRange<int>(-8, 320);
        const double scale = consume_geom(fdp, 4.0);
        const bool unpremul = fdp.ConsumeBool();

        switch (op) {
            case 0: { // RoundedRect (with optional bg_corners)
                RoundedRectParams p;
                p.width = w;
                p.height = h;
                p.radii = CornerRadii{
                    consume_geom(fdp, 200.0),
                    consume_geom(fdp, 200.0),
                    consume_geom(fdp, 200.0),
                    consume_geom(fdp, 200.0),
                };
                p.border_width = consume_geom(fdp, 100.0);
                p.scale = scale;
                p.fill_color = consume_color(fdp);
                p.border_color = consume_color(fdp);
                p.bg_color = consume_color(fdp);
                p.has_bg_corners = fdp.ConsumeBool();
                if (p.has_bg_corners) {
                    p.bg_corner_tl = consume_color(fdp);
                    p.bg_corner_tr = consume_color(fdp);
                    p.bg_corner_br = consume_color(fdp);
                    p.bg_corner_bl = consume_color(fdp);
                }
                p.unpremultiply_alpha = unpremul;
                const bool ok = renderer.render_rounded_rect(p);
                if (w <= 0 || h <= 0) assert(!ok);
                assert_buffer_invariants(renderer);
                break;
            }
            case 1: { // RoundedRectCorner
                const int corner_idx = fdp.ConsumeIntegralInRange<int>(-1, 4);
                const bool ok = renderer.render_rounded_rect_corner(
                    w, corner_idx,
                    consume_geom(fdp, 200.0),
                    consume_geom(fdp, 100.0),
                    consume_color(fdp),
                    consume_color(fdp),
                    consume_color(fdp),
                    scale,
                    unpremul
                );
                if (w <= 0 || corner_idx < 0 || corner_idx > 3) assert(!ok);
                assert_buffer_invariants(renderer);
                break;
            }
            case 2: { // ProgressBar
                ProgressBarParams p;
                p.width = w;
                p.height = h;
                p.corner_radius = consume_geom(fdp, 200.0);
                p.border_width = consume_geom(fdp, 100.0);
                p.progress_value_1 = consume_geom(fdp, 2.0);
                p.progress_value_2 = consume_geom(fdp, 2.0);
                p.vertical = fdp.ConsumeBool();
                p.reverse = fdp.ConsumeBool();
                p.scale = scale;
                p.fill_color = consume_color(fdp);
                p.border_color = consume_color(fdp);
                p.progress_color = consume_color(fdp);
                p.bg_color = consume_color(fdp);
                p.unpremultiply_alpha = unpremul;
                const bool ok = renderer.render_progress_bar(p);
                if (w <= 0 || h <= 0) assert(!ok);
                assert_buffer_invariants(renderer);
                break;
            }
            case 3: { // Slider
                SliderParams p;
                p.width = w;
                p.height = h;
                p.corner_radius = consume_geom(fdp, 200.0);
                p.border_width = consume_geom(fdp, 100.0);
                p.button_length = consume_geom(fdp, 120.0);
                p.button_corner_radius = consume_geom(fdp, 120.0);
                p.slider_value = consume_geom(fdp, 2.0);
                p.vertical = fdp.ConsumeBool();
                p.scale = scale;
                p.fill_color = consume_color(fdp);
                p.border_color = consume_color(fdp);
                p.progress_color = consume_color(fdp);
                p.button_color = consume_color(fdp);
                p.bg_color = consume_color(fdp);
                p.unpremultiply_alpha = unpremul;
                const bool ok = renderer.render_slider(p);
                if (w <= 0 || h <= 0) assert(!ok);
                assert_buffer_invariants(renderer);
                break;
            }
            case 4: { // Scrollbar
                ScrollbarParams p;
                p.width = w;
                p.height = h;
                p.corner_radius = consume_geom(fdp, 200.0);
                p.border_spacing = consume_geom(fdp, 100.0);
                p.start_value = consume_geom(fdp, 2.0);
                p.end_value = consume_geom(fdp, 2.0);
                p.vertical = fdp.ConsumeBool();
                p.scale = scale;
                p.scrollbar_color = consume_color(fdp);
                p.border_color = consume_color(fdp);
                p.bg_color = consume_color(fdp);
                p.unpremultiply_alpha = unpremul;
                const bool ok = renderer.render_scrollbar(p);
                if (w <= 0 || h <= 0) assert(!ok);
                assert_buffer_invariants(renderer);
                break;
            }
            case 5: { // VerticalSplitRect
                VerticalSplitRectParams p;
                p.width = w;
                p.height = h;
                p.corner_radius = consume_geom(fdp, 200.0);
                p.border_width = consume_geom(fdp, 100.0);
                p.left_section_width = consume_geom(fdp, 350.0);
                p.scale = scale;
                p.left_fill_color = consume_color(fdp);
                p.left_border_color = consume_color(fdp);
                p.right_fill_color = consume_color(fdp);
                p.right_border_color = consume_color(fdp);
                p.bg_color = consume_color(fdp);
                p.unpremultiply_alpha = unpremul;
                const bool ok = renderer.render_vertical_split_rect(p);
                if (w <= 0 || h <= 0) assert(!ok);
                assert_buffer_invariants(renderer);
                break;
            }
            case 6: { // Color parser fuzz
                const std::string s = fdp.ConsumeRandomLengthString(80);
                (void)Color::try_parse(s);
                break;
            }
        }
    }

    return 0;
}
