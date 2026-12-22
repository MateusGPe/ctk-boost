"""Bridge between CustomTkinter canvases and the _ctk_boost Blend2D renderer."""

from __future__ import annotations

import tkinter as tk
import weakref
from typing import Any

from . import _ctk_boost

SURFACE_TAG = "ctk_boost_surface"

_named_color_cache: dict[str, str] = {}
_canvas_states: weakref.WeakKeyDictionary[Any, CanvasRenderState] = weakref.WeakKeyDictionary()


def extract_interp_address(widget_or_tk: Any) -> int:
    """Safely extract the 64-bit Tcl_Interp pointer address (adapted from ../tkblend)."""
    if widget_or_tk is None:
        raise ValueError("Cannot extract Tcl interpreter address from None")
    if isinstance(widget_or_tk, int):
        if widget_or_tk == 0:
            raise ValueError("Invalid NULL Tcl_Interp pointer address (0)")
        return widget_or_tk

    tk_engine = getattr(widget_or_tk, "tk", widget_or_tk)
    if hasattr(tk_engine, "interpaddr"):
        addr = int(tk_engine.interpaddr())
        if addr != 0:
            return addr

    if hasattr(tk_engine, "interp"):
        interp_attr = getattr(tk_engine, "interp")
        if isinstance(interp_attr, int) and interp_attr != 0:
            return interp_attr

    raise ValueError(
        f"Object ({type(widget_or_tk).__name__}) does not expose a Tcl_Interp pointer address."
    )


def resolve_color(canvas: tk.Canvas, color: Any, fallback: str = "#00000000") -> str:
    """Normalize a color string to a format _ctk_boost accepts, resolving Tk named colors via winfo_rgb."""
    if not color:
        return fallback
    color_str = str(color).strip()
    if not color_str:
        return fallback

    if color_str == "transparent":
        return "transparent"

    # Fast path: valid hex / rgb() / rgba()
    if color_str.startswith("#") or color_str.startswith(("rgb(", "rgba(", "RGB(", "RGBA(")):
        if _ctk_boost.parse_color(color_str) is not None:
            return color_str

    cached = _named_color_cache.get(color_str)
    if cached is not None:
        return cached

    if _ctk_boost.parse_color(color_str) is not None:
        _named_color_cache[color_str] = color_str
        return color_str

    # Fallback: resolve Tk named color (e.g. "red", "gray20")
    try:
        r16, g16, b16 = canvas.winfo_rgb(color_str)
        hex_str = f"#{r16 >> 8:02x}{g16 >> 8:02x}{b16 >> 8:02x}"
        _named_color_cache[color_str] = hex_str
        return hex_str
    except tk.TclError:
        return fallback


class CanvasRenderState:
    """Holds reusable Blend2D Renderer, PhotoImage, and latest draw parameters for one CTkCanvas."""

    __slots__ = (
        "renderer",
        "photo",
        "photo_size",
        "image_item_id",
        "interp_addr",
        "mode",
        "width",
        "height",
        "corner_radius",
        "border_width",
        "fg_color",
        "border_color",
        "bg_color",
        # Background corner colors (used by CTkSegmentedButton / CTkTabview)
        "has_bg_corners",
        "bg_corner_tl",
        "bg_corner_tr",
        "bg_corner_br",
        "bg_corner_bl",
        # Progress bar
        "progress_value_1",
        "progress_value_2",
        "progress_color",
        "orientation",
        # Slider
        "button_length",
        "button_corner_radius",
        "slider_value",
        "slider_color",
        # Scrollbar
        "border_spacing",
        "start_value",
        "end_value",
        "scrollbar_color",
        # Vertical split rect
        "left_section_width",
        "left_fg_color",
        "left_border_color",
        "right_fg_color",
        "right_border_color",
        "last_key",
    )

    def __init__(self, canvas: tk.Canvas) -> None:
        self.renderer = _ctk_boost.Renderer()
        self.photo: tk.PhotoImage | None = None
        self.photo_size: tuple[int, int] = (0, 0)
        self.image_item_id: int | None = None
        self.interp_addr: int = extract_interp_address(canvas)

        self.mode: str = "rect"
        self.width: int = 0
        self.height: int = 0
        self.corner_radius: float = 0.0
        self.border_width: float = 0.0

        self.fg_color: str | None = None
        self.border_color: str | None = None
        self.bg_color: str = "#00000000"

        self.has_bg_corners: bool = False
        self.bg_corner_tl: str | None = None
        self.bg_corner_tr: str | None = None
        self.bg_corner_br: str | None = None
        self.bg_corner_bl: str | None = None

        self.progress_value_1: float = 0.0
        self.progress_value_2: float = 0.0
        self.progress_color: str | None = None
        self.orientation: str = "w"

        self.button_length: float = 12.0
        self.button_corner_radius: float = 6.0
        self.slider_value: float = 0.0
        self.slider_color: str | None = None

        self.border_spacing: float = 0.0
        self.start_value: float = 0.0
        self.end_value: float = 1.0
        self.scrollbar_color: str | None = None

        self.left_section_width: float = 0.0
        self.left_fg_color: str | None = None
        self.left_border_color: str | None = None
        self.right_fg_color: str | None = None
        self.right_border_color: str | None = None

        self.last_key: tuple[Any, ...] | None = None

    def ensure_surface(self, canvas: tk.Canvas, orig_itemconfig: Any = None) -> bool:
        """Ensure the PhotoImage and canvas image item exist for the current dimensions.

        Returns True if a new canvas item was created (so caller may trigger recoloring).
        """
        created = False
        if self.photo is None or self.photo_size != (self.width, self.height):
            self.photo = tk.PhotoImage(master=canvas, width=self.width, height=self.height)
            self.photo_size = (self.width, self.height)
            self.last_key = None
            if self.image_item_id is not None:
                if orig_itemconfig is not None:
                    orig_itemconfig(canvas, self.image_item_id, image=self.photo)
                else:
                    canvas.itemconfig(self.image_item_id, image=self.photo)

        if self.image_item_id is None or not canvas.find_withtag(SURFACE_TAG):
            self.image_item_id = canvas.create_image(
                0,
                0,
                image=self.photo,
                anchor="nw",
                tags=(SURFACE_TAG,),
            )
            canvas.tag_lower(SURFACE_TAG)
            created = True

        return created

    def render_and_blit(self, canvas: tk.Canvas, orig_itemconfig: Any = None) -> None:
        """Rasterize the current primitive with Blend2D and blit directly into the PhotoImage."""
        if self.width <= 0 or self.height <= 0:
            return

        bg = resolve_color(canvas, self.bg_color, "#00000000")
        unpremult = bg == "transparent" or (
            bg.startswith("#") and len(bg) == 9 and bg.endswith("00")
        )

        if self.mode == "rect":
            if self.fg_color is None:
                return
            fg = resolve_color(canvas, self.fg_color, "#00000000")
            bd = resolve_color(canvas, self.border_color, "#00000000") if self.border_width > 0 else "#00000000"
            if self.has_bg_corners:
                c_tl = resolve_color(canvas, self.bg_corner_tl, bg) if self.bg_corner_tl is not None else bg
                c_tr = resolve_color(canvas, self.bg_corner_tr, bg) if self.bg_corner_tr is not None else bg
                c_br = resolve_color(canvas, self.bg_corner_br, bg) if self.bg_corner_br is not None else bg
                c_bl = resolve_color(canvas, self.bg_corner_bl, bg) if self.bg_corner_bl is not None else bg
                corners_key: tuple[str, ...] | None = (c_tl, c_tr, c_br, c_bl)
            else:
                c_tl = c_tr = c_br = c_bl = None
                corners_key = None
            key: tuple[Any, ...] = (
                "rect", self.width, self.height, self.corner_radius, self.border_width, fg, bd, bg, corners_key
            )
            if key == self.last_key and self.image_item_id is not None:
                return
            self.ensure_surface(canvas, orig_itemconfig=orig_itemconfig)
            self.renderer.render_rounded_rect(
                width=self.width,
                height=self.height,
                corner_radius=self.corner_radius,
                border_width=self.border_width,
                fill_color=fg,
                border_color=bd,
                bg_color=bg,
                scale=1.0,
                unpremultiply_alpha=unpremult,
                bg_corner_tl=c_tl,
                bg_corner_tr=c_tr,
                bg_corner_br=c_br,
                bg_corner_bl=c_bl,
            )

        elif self.mode == "progress":
            if self.fg_color is None and self.progress_color is None:
                return
            fg = resolve_color(canvas, self.fg_color, "#00000000")
            bd = resolve_color(canvas, self.border_color, "#00000000") if self.border_width > 0 else "#00000000"
            prog = resolve_color(canvas, self.progress_color, "#00000000")
            orient = str(self.orientation).lower()
            vertical = orient in ("n", "s", "vertical")
            reverse = orient in ("e", "n")
            key = (
                "progress", self.width, self.height, self.corner_radius, self.border_width,
                self.progress_value_1, self.progress_value_2, vertical, reverse, fg, bd, prog, bg,
            )
            if key == self.last_key and self.image_item_id is not None:
                return
            self.ensure_surface(canvas, orig_itemconfig=orig_itemconfig)
            self.renderer.render_progress_bar(
                width=self.width,
                height=self.height,
                corner_radius=self.corner_radius,
                border_width=self.border_width,
                progress_value_1=self.progress_value_1,
                progress_value_2=self.progress_value_2,
                vertical=vertical,
                reverse=reverse,
                fill_color=fg,
                border_color=bd,
                progress_color=prog,
                bg_color=bg,
                scale=1.0,
                unpremultiply_alpha=unpremult,
            )

        elif self.mode == "slider":
            if self.fg_color is None and self.slider_color is None:
                return
            fg = resolve_color(canvas, self.fg_color, "#00000000")
            bd = resolve_color(canvas, self.border_color, "#00000000") if self.border_width > 0 else "#00000000"
            prog = resolve_color(canvas, self.progress_color, fg)
            btn = resolve_color(canvas, self.slider_color, "#ffffff")
            orient = str(self.orientation).lower()
            vertical = orient in ("n", "s", "vertical")
            key = (
                "slider", self.width, self.height, self.corner_radius, self.border_width,
                self.button_length, self.button_corner_radius, self.slider_value, vertical,
                fg, bd, prog, btn, bg,
            )
            if key == self.last_key and self.image_item_id is not None:
                return
            self.ensure_surface(canvas, orig_itemconfig=orig_itemconfig)
            self.renderer.render_slider(
                width=self.width,
                height=self.height,
                corner_radius=self.corner_radius,
                border_width=self.border_width,
                button_length=self.button_length,
                button_corner_radius=self.button_corner_radius,
                slider_value=self.slider_value,
                vertical=vertical,
                fill_color=fg,
                border_color=bd,
                progress_color=prog,
                button_color=btn,
                bg_color=bg,
                scale=1.0,
                unpremultiply_alpha=unpremult,
            )

        elif self.mode == "scrollbar":
            if self.scrollbar_color is None:
                return
            sb = resolve_color(canvas, self.scrollbar_color, "#808080")
            bd = resolve_color(canvas, self.border_color, "#00000000")
            orient = str(self.orientation).lower()
            vertical = orient in ("n", "s", "vertical")
            key = (
                "scrollbar", self.width, self.height, self.corner_radius, self.border_spacing,
                self.start_value, self.end_value, vertical, sb, bd, bg,
            )
            if key == self.last_key and self.image_item_id is not None:
                return
            self.ensure_surface(canvas, orig_itemconfig=orig_itemconfig)
            self.renderer.render_scrollbar(
                width=self.width,
                height=self.height,
                corner_radius=self.corner_radius,
                border_spacing=self.border_spacing,
                start_value=self.start_value,
                end_value=self.end_value,
                vertical=vertical,
                scrollbar_color=sb,
                border_color=bd,
                bg_color=bg,
                scale=1.0,
                unpremultiply_alpha=unpremult,
            )

        elif self.mode == "vsplit":
            if self.left_fg_color is None and self.right_fg_color is None:
                return
            l_fg = resolve_color(canvas, self.left_fg_color, "#00000000")
            r_fg = resolve_color(canvas, self.right_fg_color, l_fg)
            l_bd = resolve_color(canvas, self.left_border_color, "#00000000") if self.border_width > 0 else "#00000000"
            r_bd = resolve_color(canvas, self.right_border_color, l_bd) if self.border_width > 0 else "#00000000"
            key = (
                "vsplit", self.width, self.height, self.corner_radius, self.border_width,
                self.left_section_width, l_fg, l_bd, r_fg, r_bd, bg,
            )
            if key == self.last_key and self.image_item_id is not None:
                return
            self.ensure_surface(canvas, orig_itemconfig=orig_itemconfig)
            self.renderer.render_vertical_split_rect(
                width=self.width,
                height=self.height,
                corner_radius=self.corner_radius,
                border_width=self.border_width,
                left_section_width=self.left_section_width,
                left_fill_color=l_fg,
                left_border_color=l_bd,
                right_fill_color=r_fg,
                right_border_color=r_bd,
                bg_color=bg,
                scale=1.0,
                unpremultiply_alpha=unpremult,
            )
        else:
            return

        self.renderer.blit_to_photo(self.interp_addr, str(self.photo), 0, 0)
        self.last_key = key


def get_state(canvas: Any) -> CanvasRenderState | None:
    return _canvas_states.get(canvas)


def get_or_create_state(canvas: Any) -> CanvasRenderState:
    state = _canvas_states.get(canvas)
    if state is None:
        state = CanvasRenderState(canvas)
        _canvas_states[canvas] = state
    return state


def clear_all_states() -> None:
    _canvas_states.clear()
