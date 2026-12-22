"""Reversible, idempotent monkey-patching for CustomTkinter DrawEngine & CTkCanvas."""

from __future__ import annotations

import math
from typing import Any

from customtkinter.windows.widgets.core_rendering import CTkCanvas, DrawEngine

from .bridge import clear_all_states, get_or_create_state, get_state

_patched: bool = False
_originals: dict[str, Any] = {}

_MANAGED_TAGS = frozenset(
    {
        "inner_parts",
        "border_parts",
        "progress_parts",
        "slider_parts",
        "scrollbar_parts",
        "inner_parts_left",
        "border_parts_left",
        "inner_parts_right",
        "border_parts_right",
        "background_corner_top_left",
        "background_corner_top_right",
        "background_corner_bottom_right",
        "background_corner_bottom_left",
    }
)


def is_patched() -> bool:
    """Return True if CustomTkinter is currently patched with ctk2d."""
    return _patched


def _coerce_options(cnf: Any, kw: dict[str, Any]) -> dict[str, Any]:
    if isinstance(cnf, dict):
        merged = dict(cnf)
        merged.update(kw)
        return merged
    return kw


def _prepare_geometry(self: DrawEngine, width: float | int, height: float | int) -> tuple[int, int]:
    w = float(width)
    h = float(height)
    if not (math.isfinite(w) and math.isfinite(h)):
        raise ValueError("Non-finite geometry")
    if self._round_width_to_even_numbers:
        w = math.floor(w / 2.0) * 2.0
    if self._round_height_to_even_numbers:
        h = math.floor(h / 2.0) * 2.0
    return int(round(w)), int(round(h))


def _clear_legacy_tags(canvas: CTkCanvas, tags: tuple[str, ...]) -> None:
    for tag in tags:
        if canvas.find_withtag(tag):
            canvas.delete(tag)


def _capture_bg(canvas: CTkCanvas, state: Any) -> None:
    if state.bg_color == "#00000000":
        try:
            bg = canvas.cget("bg")
            if bg:
                state.bg_color = bg
        except Exception:
            pass


def patch() -> None:
    """Monkey-patch CustomTkinter DrawEngine and CTkCanvas to use Blend2D.

    Idempotent: calling multiple times will not double-wrap methods.
    """
    global _patched
    if _patched:
        return

    orig_draw_rect = DrawEngine.draw_rounded_rect_with_border
    orig_draw_bg_corners = DrawEngine.draw_background_corners
    orig_draw_progress = DrawEngine.draw_rounded_progress_bar_with_border
    orig_draw_slider = DrawEngine.draw_rounded_slider_with_border_and_button
    orig_draw_scrollbar = DrawEngine.draw_rounded_scrollbar
    orig_draw_vsplit = DrawEngine.draw_rounded_rect_with_border_vertical_split
    orig_itemconfig = CTkCanvas.itemconfig
    orig_itemconfigure = CTkCanvas.itemconfigure
    orig_configure = CTkCanvas.configure
    orig_config = CTkCanvas.config

    _originals.update(
        {
            "draw_rounded_rect_with_border": orig_draw_rect,
            "draw_background_corners": orig_draw_bg_corners,
            "draw_rounded_progress_bar_with_border": orig_draw_progress,
            "draw_rounded_slider_with_border_and_button": orig_draw_slider,
            "draw_rounded_scrollbar": orig_draw_scrollbar,
            "draw_rounded_rect_with_border_vertical_split": orig_draw_vsplit,
            "itemconfig": orig_itemconfig,
            "itemconfigure": orig_itemconfigure,
            "configure": orig_configure,
            "config": orig_config,
        }
    )

    def patched_draw_background_corners(
        self: DrawEngine,
        width: float | int,
        height: float | int,
    ) -> bool:
        canvas = self._canvas
        if not canvas.winfo_exists():
            return False
        _clear_legacy_tags(
            canvas,
            (
                "background_parts",
                "background_corner_top_left",
                "background_corner_top_right",
                "background_corner_bottom_right",
                "background_corner_bottom_left",
            ),
        )
        state = get_or_create_state(canvas)
        was_enabled = state.has_bg_corners
        state.has_bg_corners = True
        return not was_enabled

    def patched_draw_rounded_rect_with_border(
        self: DrawEngine,
        width: float | int,
        height: float | int,
        corner_radius: float | int,
        border_width: float | int,
        overwrite_preferred_drawing_method: str | None = None,
    ) -> bool:
        try:
            iw, ih = _prepare_geometry(self, width, height)
            r = float(corner_radius)
            bw = float(border_width)
            if not (math.isfinite(r) and math.isfinite(bw)) or iw <= 0 or ih <= 0:
                return orig_draw_rect(self, width, height, corner_radius, border_width, overwrite_preferred_drawing_method)
        except Exception:
            return orig_draw_rect(self, width, height, corner_radius, border_width, overwrite_preferred_drawing_method)

        canvas = self._canvas
        if not canvas.winfo_exists():
            return False

        _clear_legacy_tags(canvas, ("border_parts", "inner_parts"))

        state = get_or_create_state(canvas)
        state.mode = "rect"
        state.width = iw
        state.height = ih
        state.corner_radius = max(0.0, min(r, min(iw, ih) * 0.5))
        state.border_width = max(0.0, bw)
        _capture_bg(canvas, state)

        created = state.ensure_surface(canvas, orig_itemconfig=orig_itemconfig)
        if state.fg_color is not None:
            state.render_and_blit(canvas, orig_itemconfig=orig_itemconfig)
        return created

    def patched_draw_rounded_progress_bar_with_border(
        self: DrawEngine,
        width: float | int,
        height: float | int,
        corner_radius: float | int,
        border_width: float | int,
        progress_value_1: float,
        progress_value_2: float,
        orientation: str,
    ) -> bool:
        try:
            iw, ih = _prepare_geometry(self, width, height)
            r = float(corner_radius)
            bw = float(border_width)
            v1 = float(progress_value_1)
            v2 = float(progress_value_2)
            if not (math.isfinite(r) and math.isfinite(bw) and math.isfinite(v1) and math.isfinite(v2)) or iw <= 0 or ih <= 0:
                return orig_draw_progress(self, width, height, corner_radius, border_width, progress_value_1, progress_value_2, orientation)
        except Exception:
            return orig_draw_progress(self, width, height, corner_radius, border_width, progress_value_1, progress_value_2, orientation)

        canvas = self._canvas
        if not canvas.winfo_exists():
            return False

        _clear_legacy_tags(canvas, ("border_parts", "inner_parts", "progress_parts"))

        state = get_or_create_state(canvas)
        state.mode = "progress"
        state.width = iw
        state.height = ih
        state.corner_radius = max(0.0, min(r, min(iw, ih) * 0.5))
        state.border_width = max(0.0, bw)
        state.progress_value_1 = v1
        state.progress_value_2 = v2
        state.orientation = str(orientation)
        _capture_bg(canvas, state)

        created = state.ensure_surface(canvas, orig_itemconfig=orig_itemconfig)
        if state.fg_color is not None or state.progress_color is not None:
            state.render_and_blit(canvas, orig_itemconfig=orig_itemconfig)
        return created

    def patched_draw_rounded_slider_with_border_and_button(
        self: DrawEngine,
        width: float | int,
        height: float | int,
        corner_radius: float | int,
        border_width: float | int,
        button_length: float | int,
        button_corner_radius: float | int,
        slider_value: float,
        orientation: str,
    ) -> bool:
        try:
            iw, ih = _prepare_geometry(self, width, height)
            r = float(corner_radius)
            bw = float(border_width)
            bl = float(button_length)
            br = float(button_corner_radius)
            sv = float(slider_value)
            if not all(math.isfinite(x) for x in (r, bw, bl, br, sv)) or iw <= 0 or ih <= 0:
                return orig_draw_slider(self, width, height, corner_radius, border_width, button_length, button_corner_radius, slider_value, orientation)
        except Exception:
            return orig_draw_slider(self, width, height, corner_radius, border_width, button_length, button_corner_radius, slider_value, orientation)

        canvas = self._canvas
        if not canvas.winfo_exists():
            return False

        _clear_legacy_tags(canvas, ("border_parts", "inner_parts", "progress_parts", "slider_parts"))

        state = get_or_create_state(canvas)
        state.mode = "slider"
        state.width = iw
        state.height = ih
        state.corner_radius = max(0.0, min(r, min(iw, ih) * 0.5))
        state.border_width = max(0.0, bw)
        state.button_length = max(0.0, bl)
        state.button_corner_radius = max(0.0, br)
        state.slider_value = sv
        state.orientation = str(orientation)
        _capture_bg(canvas, state)

        created = state.ensure_surface(canvas, orig_itemconfig=orig_itemconfig)
        if state.fg_color is not None or state.slider_color is not None:
            state.render_and_blit(canvas, orig_itemconfig=orig_itemconfig)
        return created

    def patched_draw_rounded_scrollbar(
        self: DrawEngine,
        width: float | int,
        height: float | int,
        corner_radius: float | int,
        border_spacing: float | int,
        start_value: float,
        end_value: float,
        orientation: str,
    ) -> bool:
        try:
            iw, ih = _prepare_geometry(self, width, height)
            r = float(corner_radius)
            bs = float(border_spacing)
            sv = float(start_value)
            ev = float(end_value)
            if not all(math.isfinite(x) for x in (r, bs, sv, ev)) or iw <= 0 or ih <= 0:
                return orig_draw_scrollbar(self, width, height, corner_radius, border_spacing, start_value, end_value, orientation)
        except Exception:
            return orig_draw_scrollbar(self, width, height, corner_radius, border_spacing, start_value, end_value, orientation)

        canvas = self._canvas
        if not canvas.winfo_exists():
            return False

        _clear_legacy_tags(canvas, ("border_parts", "scrollbar_parts"))

        state = get_or_create_state(canvas)
        state.mode = "scrollbar"
        state.width = iw
        state.height = ih
        state.corner_radius = max(0.0, min(r, min(iw, ih) * 0.5))
        state.border_spacing = max(0.0, bs)
        state.start_value = sv
        state.end_value = ev
        state.orientation = str(orientation)
        _capture_bg(canvas, state)

        created = state.ensure_surface(canvas, orig_itemconfig=orig_itemconfig)
        if state.scrollbar_color is not None:
            state.render_and_blit(canvas, orig_itemconfig=orig_itemconfig)
        return created

    def patched_draw_rounded_rect_with_border_vertical_split(
        self: DrawEngine,
        width: float | int,
        height: float | int,
        corner_radius: float | int,
        border_width: float | int,
        left_section_width: float | int,
    ) -> bool:
        try:
            iw, ih = _prepare_geometry(self, width, height)
            r = float(corner_radius)
            bw = float(border_width)
            lsw = float(left_section_width)
            if not all(math.isfinite(x) for x in (r, bw, lsw)) or iw <= 0 or ih <= 0:
                return orig_draw_vsplit(self, width, height, corner_radius, border_width, left_section_width)
        except Exception:
            return orig_draw_vsplit(self, width, height, corner_radius, border_width, left_section_width)

        canvas = self._canvas
        if not canvas.winfo_exists():
            return False

        _clear_legacy_tags(
            canvas,
            ("border_parts_left", "inner_parts_left", "border_parts_right", "inner_parts_right"),
        )

        state = get_or_create_state(canvas)
        state.mode = "vsplit"
        state.width = iw
        state.height = ih
        state.corner_radius = max(0.0, min(r, min(iw, ih) * 0.5))
        state.border_width = max(0.0, bw)
        state.left_section_width = lsw
        _capture_bg(canvas, state)

        created = state.ensure_surface(canvas, orig_itemconfig=orig_itemconfig)
        if state.left_fg_color is not None or state.right_fg_color is not None:
            state.render_and_blit(canvas, orig_itemconfig=orig_itemconfig)
        return created

    def _make_itemconfig_wrapper(orig_fn: Any):
        def patched_itemconfig(self: CTkCanvas, tagOrId: Any, cnf: Any = None, **kw: Any) -> Any:
            state = get_state(self)
            if state is not None and tagOrId in _MANAGED_TAGS:
                opts = _coerce_options(cnf, kw)
                color = opts.get("fill", opts.get("outline"))
                if color is not None:
                    if tagOrId == "inner_parts":
                        state.fg_color = color
                    elif tagOrId == "border_parts":
                        state.border_color = color
                    elif tagOrId == "progress_parts":
                        state.progress_color = color
                    elif tagOrId == "slider_parts":
                        state.slider_color = color
                    elif tagOrId == "scrollbar_parts":
                        state.scrollbar_color = color
                    elif tagOrId == "inner_parts_left":
                        state.left_fg_color = color
                    elif tagOrId == "border_parts_left":
                        state.left_border_color = color
                    elif tagOrId == "inner_parts_right":
                        state.right_fg_color = color
                    elif tagOrId == "border_parts_right":
                        state.right_border_color = color
                    elif tagOrId == "background_corner_top_left":
                        state.has_bg_corners = True
                        state.bg_corner_tl = color
                    elif tagOrId == "background_corner_top_right":
                        state.has_bg_corners = True
                        state.bg_corner_tr = color
                    elif tagOrId == "background_corner_bottom_right":
                        state.has_bg_corners = True
                        state.bg_corner_br = color
                    elif tagOrId == "background_corner_bottom_left":
                        state.has_bg_corners = True
                        state.bg_corner_bl = color
                    state.render_and_blit(self, orig_itemconfig=orig_itemconfig)
                return None
            return orig_fn(self, tagOrId, cnf, **kw)

        return patched_itemconfig

    def _make_configure_wrapper(orig_fn: Any):
        def patched_configure(self: CTkCanvas, cnf: Any = None, **kw: Any) -> Any:
            res = orig_fn(self, cnf, **kw)
            state = get_state(self)
            if state is not None:
                opts = _coerce_options(cnf, kw)
                bg = opts.get("bg", opts.get("background"))
                if bg is not None:
                    state.bg_color = bg
                    state.render_and_blit(self, orig_itemconfig=orig_itemconfig)
            return res

        return patched_configure

    DrawEngine.draw_rounded_rect_with_border = patched_draw_rounded_rect_with_border
    DrawEngine.draw_background_corners = patched_draw_background_corners
    DrawEngine.draw_rounded_progress_bar_with_border = patched_draw_rounded_progress_bar_with_border
    DrawEngine.draw_rounded_slider_with_border_and_button = patched_draw_rounded_slider_with_border_and_button
    DrawEngine.draw_rounded_scrollbar = patched_draw_rounded_scrollbar
    DrawEngine.draw_rounded_rect_with_border_vertical_split = patched_draw_rounded_rect_with_border_vertical_split
    CTkCanvas.itemconfig = _make_itemconfig_wrapper(orig_itemconfig)
    CTkCanvas.itemconfigure = _make_itemconfig_wrapper(orig_itemconfigure)
    CTkCanvas.configure = _make_configure_wrapper(orig_configure)
    CTkCanvas.config = _make_configure_wrapper(orig_config)

    _patched = True


def unpatch() -> None:
    """Restore original CustomTkinter DrawEngine and CTkCanvas methods."""
    global _patched
    if not _patched:
        return

    DrawEngine.draw_rounded_rect_with_border = _originals["draw_rounded_rect_with_border"]
    DrawEngine.draw_background_corners = _originals["draw_background_corners"]
    DrawEngine.draw_rounded_progress_bar_with_border = _originals["draw_rounded_progress_bar_with_border"]
    DrawEngine.draw_rounded_slider_with_border_and_button = _originals["draw_rounded_slider_with_border_and_button"]
    DrawEngine.draw_rounded_scrollbar = _originals["draw_rounded_scrollbar"]
    DrawEngine.draw_rounded_rect_with_border_vertical_split = _originals["draw_rounded_rect_with_border_vertical_split"]
    CTkCanvas.itemconfig = _originals["itemconfig"]
    CTkCanvas.itemconfigure = _originals["itemconfigure"]
    CTkCanvas.configure = _originals["configure"]
    CTkCanvas.config = _originals["config"]

    _originals.clear()
    clear_all_states()
    _patched = False
