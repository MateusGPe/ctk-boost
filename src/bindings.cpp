#include "ctk_boost/color.hpp"
#include "ctk_boost/renderer.hpp"
#include "tk_stubs.hpp"

#include <nanobind/nanobind.h>
#include <nanobind/stl/optional.h>
#include <nanobind/stl/string.h>
#include <nanobind/stl/tuple.h>

#include <Python.h>
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <mutex>
#include <stdexcept>
#include <string>
#include <tuple>
#include <vector>

namespace nb = nanobind;
using namespace nb::literals;

namespace {

using ctk_boost::Color;
using ctk_boost::CornerRadii;
using ctk_boost::ProgressBarParams;
using ctk_boost::Renderer;
using ctk_boost::RoundedRectParams;
using ctk_boost::ScrollbarParams;
using ctk_boost::SliderParams;
using ctk_boost::VerticalSplitRectParams;

Color parse_or_throw(const std::string& s, const char* name) {
    auto parsed = Color::try_parse(s);
    if (!parsed) {
        throw nb::value_error((std::string("Invalid ") + name + ": '" + s + "'").c_str());
    }
    return *parsed;
}

void ensure_tk_stubs(Tcl_Interp* interp) {
    static std::mutex s_mutex;
    static bool s_initialized = false;
    std::lock_guard<std::mutex> lock(s_mutex);
    if (!s_initialized) {
        if (ctk_boost::init_tk_stubs(interp) != TCL_OK) {
            throw std::runtime_error("Failed to initialize Tcl/Tk stubs");
        }
        s_initialized = true;
    }
}

void clear_photo_strip(
    Tcl_Interp* interp,
    Tk_PhotoHandle photo_handle,
    int x,
    int y,
    int w,
    int h
) {
    if (w <= 0 || h <= 0) {
        return;
    }
    static thread_local std::vector<unsigned char> zero_row;
    const size_t needed_bytes = static_cast<size_t>(w) * 4;
    if (zero_row.size() < needed_bytes) {
        zero_row.assign(needed_bytes, 0);
    }
    Tk_PhotoImageBlock clear_block{};
    clear_block.pixelPtr = zero_row.data();
    clear_block.width = w;
    clear_block.height = 1;
    clear_block.pitch = 0; // repeat zeroed row across all h rows
    clear_block.pixelSize = 4;
    clear_block.offset[0] = 2;
    clear_block.offset[1] = 1;
    clear_block.offset[2] = 0;
    clear_block.offset[3] = 3;
    Tk_PhotoPutBlock(
        interp,
        photo_handle,
        &clear_block,
        x,
        y,
        w,
        h,
        TK_PHOTO_COMPOSITE_SET
    );
}

void blit_to_photo_impl(
    const Renderer& renderer,
    uintptr_t interp_addr,
    const std::string& photo_name,
    int dst_x,
    int dst_y,
    int clear_prev_w,
    int clear_prev_h
) {
    if (interp_addr == 0) {
        throw nb::value_error("Invalid NULL Tcl_Interp address (0)");
    }
    if (!renderer.data() || renderer.width() <= 0 || renderer.height() <= 0) {
        throw nb::value_error("Renderer buffer is empty; render before blitting");
    }

    auto* interp = reinterpret_cast<Tcl_Interp*>(interp_addr);
    ensure_tk_stubs(interp);

    Tk_PhotoHandle photo_handle = Tk_FindPhoto(interp, photo_name.c_str());
    if (!photo_handle) {
        throw nb::value_error(("Tk_FindPhoto failed: PhotoImage '" + photo_name + "' not found").c_str());
    }

    Tk_PhotoImageBlock block{};
    block.pixelPtr = const_cast<unsigned char*>(renderer.data());
    block.width = renderer.width();
    block.height = renderer.height();
    block.pitch = renderer.stride();
    block.pixelSize = 4;
    // PRGB32 little-endian layout: [B, G, R, A] (matching ../tkblend/src/surface.cpp)
    block.offset[0] = 2; // R
    block.offset[1] = 1; // G
    block.offset[2] = 0; // B
    block.offset[3] = 3; // A

    const auto blit_start = std::chrono::steady_clock::now();
    Tk_PhotoPutBlock(
        interp,
        photo_handle,
        &block,
        dst_x,
        dst_y,
        block.width,
        block.height,
        TK_PHOTO_COMPOSITE_SET
    );

    if (clear_prev_w > block.width || clear_prev_h > block.height) {
        int photo_w = 0;
        int photo_h = 0;
        Tk_PhotoGetSize(photo_handle, &photo_w, &photo_h);
        const int max_w = std::max(0, std::min(clear_prev_w, photo_w - dst_x));
        const int max_h = std::max(0, std::min(clear_prev_h, photo_h - dst_y));
        if (max_w > block.width) {
            clear_photo_strip(interp, photo_handle, dst_x + block.width, dst_y, max_w - block.width, max_h);
        }
        if (max_h > block.height) {
            clear_photo_strip(interp, photo_handle, dst_x, dst_y + block.height, std::min(block.width, max_w), max_h - block.height);
        }
    }

    const auto blit_elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now() - blit_start
    ).count();
    Renderer::record_blit_ns(blit_elapsed > 0 ? static_cast<uint64_t>(blit_elapsed) : 0);
}

bool render_with_radii(
    Renderer& renderer,
    int width,
    int height,
    double tl,
    double tr,
    double br,
    double bl,
    double border_width,
    const std::string& fill_color,
    const std::string& border_color,
    const std::string& bg_color,
    double scale,
    bool unpremultiply_alpha,
    const std::optional<std::string>& bg_corner_tl = std::nullopt,
    const std::optional<std::string>& bg_corner_tr = std::nullopt,
    const std::optional<std::string>& bg_corner_br = std::nullopt,
    const std::optional<std::string>& bg_corner_bl = std::nullopt
) {
    if (width <= 0 || height <= 0) {
        throw nb::value_error("width and height must be positive integers");
    }

    RoundedRectParams params;
    params.width = width;
    params.height = height;
    params.radii = CornerRadii{tl, tr, br, bl};
    params.border_width = border_width;
    params.scale = scale;
    params.fill_color = parse_or_throw(fill_color, "fill_color");
    params.border_color = parse_or_throw(border_color, "border_color");
    params.bg_color = parse_or_throw(bg_color, "bg_color");
    params.unpremultiply_alpha = unpremultiply_alpha;
    if (bg_corner_tl || bg_corner_tr || bg_corner_br || bg_corner_bl) {
        params.has_bg_corners = true;
        params.bg_corner_tl = bg_corner_tl ? parse_or_throw(*bg_corner_tl, "bg_corner_tl") : params.bg_color;
        params.bg_corner_tr = bg_corner_tr ? parse_or_throw(*bg_corner_tr, "bg_corner_tr") : params.bg_color;
        params.bg_corner_br = bg_corner_br ? parse_or_throw(*bg_corner_br, "bg_corner_br") : params.bg_color;
        params.bg_corner_bl = bg_corner_bl ? parse_or_throw(*bg_corner_bl, "bg_corner_bl") : params.bg_color;
    }

    if (!renderer.render_rounded_rect(params)) {
        throw nb::value_error("width and height exceed maximum supported surface size");
    }
    return true;
}

} // namespace

NB_MODULE(_ctk_boost, m) {
    m.doc() = "ctk-boost pure C++20 SDF rendering backend";

    m.def(
        "parse_color",
        [](const std::string& s) -> std::optional<std::tuple<int, int, int, int>> {
            auto c = Color::try_parse(s);
            if (!c) return std::nullopt;
            return std::make_tuple(int(c->r), int(c->g), int(c->b), int(c->a));
        },
        "color"_a,
        "Parse a hex, rgb()/rgba(), or 'transparent' color string into (r, g, b, a)."
    );

    m.def(
        "get_render_stats",
        []() {
            const auto stats = Renderer::get_global_stats();
            nb::dict d;
            d["render_count"] = stats.render_count;
            d["realloc_count"] = stats.realloc_count;
            d["total_raster_ns"] = stats.total_raster_ns;
            d["blit_count"] = stats.blit_count;
            d["total_blit_ns"] = stats.total_blit_ns;
            return d;
        },
        "Return cumulative native C++20 raster/blit/reallocation counters."
    );
    m.def(
        "reset_render_stats",
        &Renderer::reset_global_stats,
        "Reset cumulative native C++20 raster/blit/reallocation counters."
    );

    nb::class_<Renderer>(m, "Renderer")
        .def(nb::init<>())
        .def_prop_ro("width", &Renderer::width)
        .def_prop_ro("height", &Renderer::height)
        .def_prop_ro("cap_width", &Renderer::cap_width)
        .def_prop_ro("cap_height", &Renderer::cap_height)
        .def_prop_ro("stride", &Renderer::stride)
        .def_prop_ro("render_count", &Renderer::render_count)
        .def_prop_ro("realloc_count", &Renderer::realloc_count)
        .def_prop_ro("last_raster_ns", &Renderer::last_raster_ns)
        .def_prop_ro("total_raster_ns", &Renderer::total_raster_ns)
        .def("reset_stats", &Renderer::reset_stats)
        .def("set_logical_size", &Renderer::set_logical_size, "width"_a, "height"_a)
        .def(
            "render_rounded_rect_corner",
            [](Renderer& self,
               int size,
               int corner_index,
               double radius,
               double border_width,
               const std::string& fill_color,
               const std::string& border_color,
               const std::string& bg_color,
               double scale,
               bool unpremultiply_alpha) {
                if (size <= 0) {
                    throw nb::value_error("corner size must be a positive integer");
                }
                if (corner_index < 0 || corner_index > 3) {
                    throw nb::value_error("corner_index must be in 0..3 (TL, TR, BR, BL)");
                }
                return self.render_rounded_rect_corner(
                    size,
                    corner_index,
                    radius,
                    border_width,
                    parse_or_throw(fill_color, "fill_color"),
                    parse_or_throw(border_color, "border_color"),
                    parse_or_throw(bg_color, "bg_color"),
                    scale,
                    unpremultiply_alpha
                );
            },
            "size"_a,
            "corner_index"_a,
            "radius"_a,
            "border_width"_a = 0.0,
            "fill_color"_a = "#000000",
            "border_color"_a = "#000000",
            "bg_color"_a = "#00000000",
            "scale"_a = 1.0,
            "unpremultiply_alpha"_a = false
        )
        .def(
            "render_rounded_rect",
            [](Renderer& self,
               int width,
               int height,
               double corner_radius,
               double border_width,
               const std::string& fill_color,
               const std::string& border_color,
               const std::string& bg_color,
               double scale,
               bool unpremultiply_alpha,
               const std::optional<std::string>& bg_corner_tl,
               const std::optional<std::string>& bg_corner_tr,
               const std::optional<std::string>& bg_corner_br,
               const std::optional<std::string>& bg_corner_bl) {
                return render_with_radii(
                    self, width, height,
                    corner_radius, corner_radius, corner_radius, corner_radius,
                    border_width, fill_color, border_color, bg_color,
                    scale, unpremultiply_alpha,
                    bg_corner_tl, bg_corner_tr, bg_corner_br, bg_corner_bl
                );
            },
            "width"_a,
            "height"_a,
            "corner_radius"_a = 0.0,
            "border_width"_a = 0.0,
            "fill_color"_a = "#000000",
            "border_color"_a = "#000000",
            "bg_color"_a = "#00000000",
            "scale"_a = 1.0,
            "unpremultiply_alpha"_a = false,
            "bg_corner_tl"_a = nb::none(),
            "bg_corner_tr"_a = nb::none(),
            "bg_corner_br"_a = nb::none(),
            "bg_corner_bl"_a = nb::none()
        )
        .def(
            "render_rounded_rect_radii",
            &render_with_radii,
            "width"_a,
            "height"_a,
            "tl"_a = 0.0,
            "tr"_a = 0.0,
            "br"_a = 0.0,
            "bl"_a = 0.0,
            "border_width"_a = 0.0,
            "fill_color"_a = "#000000",
            "border_color"_a = "#000000",
            "bg_color"_a = "#00000000",
            "scale"_a = 1.0,
            "unpremultiply_alpha"_a = false,
            "bg_corner_tl"_a = nb::none(),
            "bg_corner_tr"_a = nb::none(),
            "bg_corner_br"_a = nb::none(),
            "bg_corner_bl"_a = nb::none()
        )
        .def(
            "render_progress_bar",
            [](Renderer& self,
               int width,
               int height,
               double corner_radius,
               double border_width,
               double progress_value_1,
               double progress_value_2,
               bool vertical,
               bool reverse,
               const std::string& fill_color,
               const std::string& border_color,
               const std::string& progress_color,
               const std::string& bg_color,
               double scale,
               bool unpremultiply_alpha) {
                if (width <= 0 || height <= 0) {
                    throw nb::value_error("width and height must be positive integers");
                }
                ProgressBarParams params;
                params.width = width;
                params.height = height;
                params.corner_radius = corner_radius;
                params.border_width = border_width;
                params.progress_value_1 = progress_value_1;
                params.progress_value_2 = progress_value_2;
                params.vertical = vertical;
                params.reverse = reverse;
                params.scale = scale;
                params.fill_color = parse_or_throw(fill_color, "fill_color");
                params.border_color = parse_or_throw(border_color, "border_color");
                params.progress_color = parse_or_throw(progress_color, "progress_color");
                params.bg_color = parse_or_throw(bg_color, "bg_color");
                params.unpremultiply_alpha = unpremultiply_alpha;
                return self.render_progress_bar(params);
            },
            "width"_a,
            "height"_a,
            "corner_radius"_a = 0.0,
            "border_width"_a = 0.0,
            "progress_value_1"_a = 0.0,
            "progress_value_2"_a = 0.0,
            "vertical"_a = false,
            "reverse"_a = false,
            "fill_color"_a = "#000000",
            "border_color"_a = "#000000",
            "progress_color"_a = "#1f6aa5",
            "bg_color"_a = "#00000000",
            "scale"_a = 1.0,
            "unpremultiply_alpha"_a = false
        )
        .def(
            "render_slider",
            [](Renderer& self,
               int width,
               int height,
               double corner_radius,
               double border_width,
               double button_length,
               double button_corner_radius,
               double slider_value,
               bool vertical,
               const std::string& fill_color,
               const std::string& border_color,
               const std::string& progress_color,
               const std::string& button_color,
               const std::string& bg_color,
               double scale,
               bool unpremultiply_alpha) {
                if (width <= 0 || height <= 0) {
                    throw nb::value_error("width and height must be positive integers");
                }
                SliderParams params;
                params.width = width;
                params.height = height;
                params.corner_radius = corner_radius;
                params.border_width = border_width;
                params.button_length = button_length;
                params.button_corner_radius = button_corner_radius;
                params.slider_value = slider_value;
                params.vertical = vertical;
                params.scale = scale;
                params.fill_color = parse_or_throw(fill_color, "fill_color");
                params.border_color = parse_or_throw(border_color, "border_color");
                params.progress_color = parse_or_throw(progress_color, "progress_color");
                params.button_color = parse_or_throw(button_color, "button_color");
                params.bg_color = parse_or_throw(bg_color, "bg_color");
                params.unpremultiply_alpha = unpremultiply_alpha;
                return self.render_slider(params);
            },
            "width"_a,
            "height"_a,
            "corner_radius"_a = 0.0,
            "border_width"_a = 0.0,
            "button_length"_a = 12.0,
            "button_corner_radius"_a = 6.0,
            "slider_value"_a = 0.0,
            "vertical"_a = false,
            "fill_color"_a = "#000000",
            "border_color"_a = "#000000",
            "progress_color"_a = "#1f6aa5",
            "button_color"_a = "#ffffff",
            "bg_color"_a = "#00000000",
            "scale"_a = 1.0,
            "unpremultiply_alpha"_a = false
        )
        .def(
            "render_scrollbar",
            [](Renderer& self,
               int width,
               int height,
               double corner_radius,
               double border_spacing,
               double start_value,
               double end_value,
               bool vertical,
               const std::string& scrollbar_color,
               const std::string& border_color,
               const std::string& bg_color,
               double scale,
               bool unpremultiply_alpha) {
                if (width <= 0 || height <= 0) {
                    throw nb::value_error("width and height must be positive integers");
                }
                ScrollbarParams params;
                params.width = width;
                params.height = height;
                params.corner_radius = corner_radius;
                params.border_spacing = border_spacing;
                params.start_value = start_value;
                params.end_value = end_value;
                params.vertical = vertical;
                params.scale = scale;
                params.scrollbar_color = parse_or_throw(scrollbar_color, "scrollbar_color");
                params.border_color = parse_or_throw(border_color, "border_color");
                params.bg_color = parse_or_throw(bg_color, "bg_color");
                params.unpremultiply_alpha = unpremultiply_alpha;
                return self.render_scrollbar(params);
            },
            "width"_a,
            "height"_a,
            "corner_radius"_a = 0.0,
            "border_spacing"_a = 0.0,
            "start_value"_a = 0.0,
            "end_value"_a = 1.0,
            "vertical"_a = true,
            "scrollbar_color"_a = "#808080",
            "border_color"_a = "#00000000",
            "bg_color"_a = "#00000000",
            "scale"_a = 1.0,
            "unpremultiply_alpha"_a = false
        )
        .def(
            "render_vertical_split_rect",
            [](Renderer& self,
               int width,
               int height,
               double corner_radius,
               double border_width,
               double left_section_width,
               const std::string& left_fill_color,
               const std::string& left_border_color,
               const std::string& right_fill_color,
               const std::string& right_border_color,
               const std::string& bg_color,
               double scale,
               bool unpremultiply_alpha) {
                if (width <= 0 || height <= 0) {
                    throw nb::value_error("width and height must be positive integers");
                }
                VerticalSplitRectParams params;
                params.width = width;
                params.height = height;
                params.corner_radius = corner_radius;
                params.border_width = border_width;
                params.left_section_width = left_section_width;
                params.scale = scale;
                params.left_fill_color = parse_or_throw(left_fill_color, "left_fill_color");
                params.left_border_color = parse_or_throw(left_border_color, "left_border_color");
                params.right_fill_color = parse_or_throw(right_fill_color, "right_fill_color");
                params.right_border_color = parse_or_throw(right_border_color, "right_border_color");
                params.bg_color = parse_or_throw(bg_color, "bg_color");
                params.unpremultiply_alpha = unpremultiply_alpha;
                return self.render_vertical_split_rect(params);
            },
            "width"_a,
            "height"_a,
            "corner_radius"_a = 0.0,
            "border_width"_a = 0.0,
            "left_section_width"_a = 0.0,
            "left_fill_color"_a = "#000000",
            "left_border_color"_a = "#000000",
            "right_fill_color"_a = "#000000",
            "right_border_color"_a = "#000000",
            "bg_color"_a = "#00000000",
            "scale"_a = 1.0,
            "unpremultiply_alpha"_a = false
        )
        .def(
            "buffer",
            [](const Renderer& self) -> nb::object {
                if (!self.data() || self.byte_size() == 0) {
                    return nb::none();
                }
                PyObject* mv = PyMemoryView_FromMemory(
                    reinterpret_cast<char*>(const_cast<uint8_t*>(self.data())),
                    static_cast<Py_ssize_t>(self.byte_size()),
                    PyBUF_READ
                );
                if (!mv) {
                    throw std::runtime_error("Failed to create memoryview from Renderer buffer");
                }
                return nb::steal(mv);
            },
            "Return a read-only zero-copy memoryview over the PRGB32 pixel buffer."
        )
        .def(
            "blit_to_photo",
            &blit_to_photo_impl,
            "interp_addr"_a,
            "photo_name"_a,
            "dst_x"_a = 0,
            "dst_y"_a = 0,
            "clear_prev_w"_a = 0,
            "clear_prev_h"_a = 0,
            "Blit the rendered pixel buffer directly into a Tkinter PhotoImage via Tk_PhotoPutBlock."
        );
}
