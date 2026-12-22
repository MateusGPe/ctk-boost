"""Bridge between CustomTkinter canvases and the _ctk_boost C++20 SDF renderer."""

from __future__ import annotations

import atexit
import math
import time
import weakref
from typing import TYPE_CHECKING, Any

from . import _ctk_boost

if TYPE_CHECKING:
    import tkinter as tk

_tk_module: Any = None


def _get_tk() -> Any:
    """Lazily import tkinter so importing ctk_boost works without Tk installed."""
    global _tk_module
    if _tk_module is None:
        import tkinter as tk_mod

        _tk_module = tk_mod
    return _tk_module

SURFACE_TAG = "ctk_boost_surface"

_named_color_cache: dict[str, str] = {}
_canvas_states: weakref.WeakKeyDictionary[Any, CanvasRenderState] = weakref.WeakKeyDictionary()

# Shared 9-slice corner PhotoImage cache per Tcl interpreter
# key: (csize, corner_index, r_key, bw_key, fg, bd, bg, straight) -> tk.PhotoImage
_corner_photo_cache: dict[int, dict[tuple[Any, ...], tk.PhotoImage]] = {}
_corner_renderers: dict[int, Any] = {}
_interp_tokens: dict[int, object] = {}
_interp_finalizers: dict[int, weakref.finalize] = {}

# Capacity rounding & shrink hysteresis for fallback full-frame path (mirrors src/renderer.cpp)
_SMALL_ALIGN = 32
_LARGE_ALIGN = 64
_SMALL_THRESHOLD = 256
_HUGE_THRESHOLD = 1024
_SHRINK_HYSTERESIS_FRAMES = 8

# Coalesced after_idle batch flushing (one Tcl after_idle callback per interpreter)
_coalescing_enabled: bool = True
_dirty_by_interp: dict[int, weakref.WeakSet[CanvasRenderState]] = {}
_scheduled_after: dict[int, tuple[weakref.ref[Any], str]] = {}

# Opt-in lightweight phase profiling hooks
_profiling_enabled: bool = False
_prof_photo_realloc_count: int = 0
_prof_photo_create_ns: int = 0
_prof_raster_call_ns: int = 0
_prof_blit_call_ns: int = 0
_prof_render_calls: int = 0
_prof_cache_hits: int = 0


def _align_up(value: int, alignment: int) -> int:
    return ((value + alignment - 1) // alignment) * alignment


def _calc_photo_capacity(needed: int, current_cap: int) -> int:
    if needed <= current_cap:
        return current_cap
    if needed <= _SMALL_THRESHOLD:
        return _align_up(needed, _SMALL_ALIGN)
    if needed > _HUGE_THRESHOLD:
        return _align_up(needed, _LARGE_ALIGN)
    return _align_up(needed + needed // 4, _LARGE_ALIGN)


def _calc_photo_shrink_capacity(needed: int) -> int:
    if needed <= _SMALL_THRESHOLD:
        return _align_up(needed, _SMALL_ALIGN)
    if needed > _HUGE_THRESHOLD:
        return _align_up(needed, _LARGE_ALIGN)
    return _align_up(needed + needed // 4, _LARGE_ALIGN)


def _should_shrink_axis(needed: int, current_cap: int) -> bool:
    return current_cap > _SMALL_THRESHOLD and (needed * 2 + 128) < current_cap


def _is_transparent_color(color: str) -> bool:
    return color == "transparent" or (
        color.startswith("#") and len(color) == 9 and color.endswith("00")
    )


def _is_tk_rect_compatible(color: str) -> bool:
    """Return True if color can be rendered directly with a Tk Canvas rectangle (opaque or transparent)."""
    if color == "transparent":
        return True
    parsed = _ctk_boost.parse_color(color)
    if parsed is None:
        return False
    return parsed[3] in (0, 255)


def _to_tk_fill(color: str) -> str:
    """Convert resolved color string to Tk Canvas fill argument (empty string for transparent)."""
    if _is_transparent_color(color):
        return ""
    if color.startswith("#") and len(color) == 9:
        return color[:7]
    if color.startswith("#") and len(color) == 5:
        return color[:4]
    parsed = _ctk_boost.parse_color(color)
    if parsed is not None:
        r, g, b, a = parsed
        if a == 0:
            return ""
        return f"#{r:02x}{g:02x}{b:02x}"
    return color


def _get_corner_photo(
    canvas: tk.Canvas,
    interp_addr: int,
    csize: int,
    corner_index: int,
    radius: float,
    border_width: float,
    fg: str,
    bd: str,
    bg: str,
    unpremult: bool,
) -> tk.PhotoImage:
    cache = _corner_photo_cache.get(interp_addr)
    if cache is None:
        cache = {}
        _corner_photo_cache[interp_addr] = cache

    key = (csize, corner_index, round(radius, 3), round(border_width, 3), fg, bd, bg, unpremult)
    photo = cache.get(key)
    if photo is not None:
        return photo

    global _prof_photo_realloc_count, _prof_photo_create_ns, _prof_raster_call_ns, _prof_blit_call_ns
    renderer = _corner_renderers.get(interp_addr)
    if renderer is None:
        renderer = _ctk_boost.Renderer()
        _corner_renderers[interp_addr] = renderer

    t0 = time.perf_counter_ns() if _profiling_enabled else 0
    master = canvas.winfo_toplevel()
    photo = _get_tk().PhotoImage(master=master, width=csize, height=csize)
    if _profiling_enabled:
        t1 = time.perf_counter_ns()
        _prof_photo_realloc_count += 1
        _prof_photo_create_ns += t1 - t0
    else:
        t1 = 0

    renderer.render_rounded_rect_corner(
        size=csize,
        corner_index=corner_index,
        radius=radius,
        border_width=border_width,
        fill_color=fg,
        border_color=bd,
        bg_color=bg,
        scale=1.0,
        unpremultiply_alpha=unpremult,
    )
    if _profiling_enabled:
        t2 = time.perf_counter_ns()
        _prof_raster_call_ns += t2 - t1
        renderer.blit_to_photo(interp_addr, str(photo), 0, 0, 0, 0)
        _prof_blit_call_ns += time.perf_counter_ns() - t2
    else:
        renderer.blit_to_photo(interp_addr, str(photo), 0, 0, 0, 0)

    cache[key] = photo
    return photo


def set_coalescing_enabled(enabled: bool) -> None:
    """Enable or disable after_idle coalescing of redraws across resize/config bursts."""
    global _coalescing_enabled
    _coalescing_enabled = bool(enabled)
    if not _coalescing_enabled:
        flush_pending()


def flush_pending(interp_addr: int | None = None) -> None:
    """Immediately flush pending coalesced renders for one or all Tk interpreters."""
    if interp_addr is not None:
        interp_keys = [interp_addr] if interp_addr in _dirty_by_interp else []
    else:
        interp_keys = list(_dirty_by_interp.keys())

    for key in interp_keys:
        _scheduled_after.pop(key, None)
        pending = _dirty_by_interp.pop(key, None)
        if not pending:
            continue
        for state in pending:
            if not state.dirty:
                continue
            state.dirty = False
            canvas = state.canvas_ref()
            if canvas is None:
                continue
            try:
                if not canvas.winfo_exists():
                    continue
                state.render_and_blit(canvas, orig_itemconfig=state.orig_itemconfig)
            except _get_tk().TclError:
                continue


def set_profiling_enabled(enabled: bool) -> None:
    """Enable or disable opt-in phase timing hooks inside bridge.py."""
    global _profiling_enabled
    _profiling_enabled = bool(enabled)


def reset_profile_stats() -> None:
    """Reset both Python bridge phase counters and native C++20 render stats."""
    global _prof_photo_realloc_count, _prof_photo_create_ns
    global _prof_raster_call_ns, _prof_blit_call_ns
    global _prof_render_calls, _prof_cache_hits
    _prof_photo_realloc_count = 0
    _prof_photo_create_ns = 0
    _prof_raster_call_ns = 0
    _prof_blit_call_ns = 0
    _prof_render_calls = 0
    _prof_cache_hits = 0
    if hasattr(_ctk_boost, "reset_render_stats"):
        _ctk_boost.reset_render_stats()


def get_profile_stats() -> dict[str, int]:
    """Return combined Python bridge and native C++20 profiling counters."""
    stats: dict[str, int] = {
        "photo_realloc_count": _prof_photo_realloc_count,
        "photo_create_ns": _prof_photo_create_ns,
        "py_raster_call_ns": _prof_raster_call_ns,
        "py_blit_call_ns": _prof_blit_call_ns,
        "py_render_calls": _prof_render_calls,
        "py_cache_hits": _prof_cache_hits,
    }
    if hasattr(_ctk_boost, "get_render_stats"):
        native = _ctk_boost.get_render_stats()
        stats["native_render_count"] = int(native["render_count"])
        stats["native_realloc_count"] = int(native["realloc_count"])
        stats["native_total_raster_ns"] = int(native["total_raster_ns"])
        stats["native_blit_count"] = int(native["blit_count"])
        stats["native_total_blit_ns"] = int(native["total_blit_ns"])
    else:
        stats["native_render_count"] = 0
        stats["native_realloc_count"] = 0
        stats["native_total_raster_ns"] = 0
        stats["native_blit_count"] = 0
        stats["native_total_blit_ns"] = 0
    return stats


def extract_interp_address(widget_or_tk: Any) -> int:
    """Safely extract the 64-bit Tcl_Interp pointer address (adapted from ../tkblend)."""
    if widget_or_tk is None:
        raise ValueError("Cannot extract Tcl interpreter address from None")
    if isinstance(widget_or_tk, int):
        if widget_or_tk == 0:
            raise ValueError("Invalid NULL Tcl_Interp pointer address (0)")
        if widget_or_tk < 0:
            raise ValueError(f"Invalid negative Tcl_Interp pointer address ({widget_or_tk})")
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

    if color_str.startswith("#") or color_str.startswith(("rgb(", "rgba(", "RGB(", "RGBA(")):
        if _ctk_boost.parse_color(color_str) is not None:
            return color_str

    cached = _named_color_cache.get(color_str)
    if cached is not None:
        return cached

    if _ctk_boost.parse_color(color_str) is not None:
        _named_color_cache[color_str] = color_str
        return color_str

    try:
        r16, g16, b16 = canvas.winfo_rgb(color_str)
        hex_str = f"#{r16 >> 8:02x}{g16 >> 8:02x}{b16 >> 8:02x}"
        _named_color_cache[color_str] = hex_str
        return hex_str
    except _get_tk().TclError:
        return fallback


class CanvasRenderState:
    """Holds 9-slice canvas items or reusable fallback Renderer/PhotoImage for one CTkCanvas."""

    __slots__ = (
        "__weakref__",
        "renderer",
        "photo",
        "photo_name",
        "photo_cap_size",
        "photo_shrink_streak",
        "last_blit_size",
        "image_item_id",
        "interp_addr",
        "canvas_ref",
        "orig_itemconfig",
        "dirty",
        "surface_initialized",
        "legacy_tags_cleared",
        # 9-slice state
        "ns_active",
        "ns_style_key",
        "ns_csize",
        "ns_bw_i",
        "ns_corners",      # [tl_id, tr_id, br_id, bl_id]
        "ns_fill_rects",   # [center_id, top_id, bot_id] (or [fill_id] for sharp)
        "ns_border_rects", # [top_id, bot_id, left_id, right_id] (or [outer_id] for sharp)
        # Primitive parameters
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
        self.photo_name: str = ""
        self.photo_cap_size: tuple[int, int] = (0, 0)
        self.photo_shrink_streak: int = 0
        self.last_blit_size: tuple[int, int] = (0, 0)
        self.image_item_id: int | None = None
        self.interp_addr: int = extract_interp_address(canvas)
        self.canvas_ref: weakref.ref[tk.Canvas] = weakref.ref(canvas)
        self.orig_itemconfig: Any = None
        self.dirty: bool = False
        self.surface_initialized: bool = False
        self.legacy_tags_cleared: int = 0

        self.ns_active: bool = False
        self.ns_style_key: tuple[Any, ...] | None = None
        self.ns_csize: int = 0
        self.ns_bw_i: int = 0
        self.ns_corners: list[int] | None = None
        self.ns_fill_rects: list[int] | None = None
        self.ns_border_rects: list[int] | None = None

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

    def _clear_9slice_items(self, canvas: tk.Canvas) -> None:
        if not self.ns_active and not self.ns_corners and not self.ns_fill_rects and not self.ns_border_rects:
            return
        for group in (self.ns_corners, self.ns_fill_rects, self.ns_border_rects):
            if group:
                for item_id in group:
                    canvas.delete(item_id)
        self.ns_corners = None
        self.ns_fill_rects = None
        self.ns_border_rects = None
        self.ns_active = False
        self.ns_style_key = None

    def _clear_full_surface_item(self, canvas: tk.Canvas) -> None:
        if self.image_item_id is not None:
            canvas.delete(self.image_item_id)
            self.image_item_id = None
        self.photo = None
        self.photo_name = ""
        self.photo_cap_size = (0, 0)
        self.last_blit_size = (0, 0)

    def _render_rect_9slice(
        self,
        canvas: tk.Canvas,
        w: int,
        h: int,
        r: float,
        bw: float,
        fg: str,
        bd: str,
        bg: str,
        c_tl: str | None,
        c_tr: str | None,
        c_br: str | None,
        c_bl: str | None,
        unpremult: bool,
        orig_itemconfig: Any = None,
    ) -> None:
        """Render an axis-aligned rounded or sharp rectangle using cached corner PhotoImages + Tk rects."""
        global _prof_render_calls
        if self.image_item_id is not None:
            self._clear_full_surface_item(canvas)

        ic = orig_itemconfig if orig_itemconfig is not None else type(canvas).itemconfig
        tk_call = canvas.tk.call
        canvas_w = canvas._w

        if r <= 0.0:
            # Sharp rectangle: 1 fill rect (+ optional 1 border rect), zero PhotoImages
            bw_i = max(0, int(round(bw)))
            has_bd = bw_i > 0 and not _is_transparent_color(bd)
            has_fg = not _is_transparent_color(fg)
            style_key: tuple[Any, ...] = ("ns_sharp", bw_i, fg, bd)
            if not self.ns_active or self.ns_style_key != style_key:
                self._clear_9slice_items(canvas)
                if has_bd:
                    outer_id = canvas.create_rectangle(
                        0, 0, w, h, fill=_to_tk_fill(bd), width=0, outline="", tags=(SURFACE_TAG,)
                    )
                    self.ns_border_rects = [outer_id]
                if has_fg:
                    ix0 = min(bw_i, w)
                    iy0 = min(bw_i, h)
                    ix1 = max(ix0, w - bw_i)
                    iy1 = max(iy0, h - bw_i)
                    fill_id = canvas.create_rectangle(
                        ix0, iy0, ix1, iy1, fill=_to_tk_fill(fg), width=0, outline="", tags=(SURFACE_TAG,)
                    )
                    self.ns_fill_rects = [fill_id]
                canvas.tag_lower(SURFACE_TAG)
                self.ns_active = True
                self.ns_style_key = style_key
                self.ns_csize = 0
                self.ns_bw_i = bw_i
            else:
                if self.ns_border_rects:
                    tk_call(canvas_w, "coords", self.ns_border_rects[0], 0, 0, w, h)
                if self.ns_fill_rects:
                    ix0 = min(bw_i, w)
                    iy0 = min(bw_i, h)
                    ix1 = max(ix0, w - bw_i)
                    iy1 = max(iy0, h - bw_i)
                    tk_call(canvas_w, "coords", self.ns_fill_rects[0], ix0, iy0, ix1, iy1)
        else:
            csize = max(1, int(math.ceil(max(r, bw))))
            bw_i = max(0, int(round(bw)))
            has_bd = bw_i > 0 and not _is_transparent_color(bd)
            has_fg = not _is_transparent_color(fg)
            bg_tl = c_tl if c_tl is not None else bg
            bg_tr = c_tr if c_tr is not None else bg
            bg_br = c_br if c_br is not None else bg
            bg_bl = c_bl if c_bl is not None else bg
            style_key = ("ns_round", csize, round(r, 3), round(bw, 3), bw_i, fg, bd, bg_tl, bg_tr, bg_br, bg_bl, unpremult)

            x1, x2 = csize, w - csize
            y1, y2 = csize, h - csize

            if not self.ns_active or self.ns_style_key != style_key:
                # Rebuild only if topology (has_bd/has_fg/csize) or style changed
                same_topology = (
                    self.ns_active
                    and self.ns_corners is not None
                    and bool(self.ns_border_rects) == has_bd
                    and bool(self.ns_fill_rects) == has_fg
                )
                photos = [
                    _get_corner_photo(canvas, self.interp_addr, csize, idx, r, bw, fg, bd, c_bg, unpremult)
                    for idx, c_bg in enumerate((bg_tl, bg_tr, bg_br, bg_bl))
                ]
                corner_coords = ((0, 0), (x2, 0), (x2, y2), (0, y2))

                if same_topology and self.ns_corners is not None:
                    for item_id, photo, (cx, cy) in zip(self.ns_corners, photos, corner_coords):
                        ic(canvas, item_id, image=photo)
                        tk_call(canvas_w, "coords", item_id, cx, cy)
                    if self.ns_fill_rects:
                        fg_tk = _to_tk_fill(fg)
                        for item_id in self.ns_fill_rects:
                            ic(canvas, item_id, fill=fg_tk)
                        tk_call(canvas_w, "coords", self.ns_fill_rects[0], bw_i, y1, w - bw_i, y2)
                        tk_call(canvas_w, "coords", self.ns_fill_rects[1], x1, bw_i, x2, y1)
                        tk_call(canvas_w, "coords", self.ns_fill_rects[2], x1, y2, x2, h - bw_i)
                    if self.ns_border_rects:
                        bd_tk = _to_tk_fill(bd)
                        for item_id in self.ns_border_rects:
                            ic(canvas, item_id, fill=bd_tk)
                        tk_call(canvas_w, "coords", self.ns_border_rects[0], x1, 0, x2, bw_i)
                        tk_call(canvas_w, "coords", self.ns_border_rects[1], x1, h - bw_i, x2, h)
                        tk_call(canvas_w, "coords", self.ns_border_rects[2], 0, y1, bw_i, y2)
                        tk_call(canvas_w, "coords", self.ns_border_rects[3], w - bw_i, y1, w, y2)
                else:
                    self._clear_9slice_items(canvas)
                    self.ns_corners = [
                        canvas.create_image(cx, cy, image=photo, anchor="nw", tags=(SURFACE_TAG,))
                        for photo, (cx, cy) in zip(photos, corner_coords)
                    ]
                    if has_fg:
                        fg_tk = _to_tk_fill(fg)
                        self.ns_fill_rects = [
                            canvas.create_rectangle(bw_i, y1, w - bw_i, y2, fill=fg_tk, width=0, outline="", tags=(SURFACE_TAG,)),
                            canvas.create_rectangle(x1, bw_i, x2, y1, fill=fg_tk, width=0, outline="", tags=(SURFACE_TAG,)),
                            canvas.create_rectangle(x1, y2, x2, h - bw_i, fill=fg_tk, width=0, outline="", tags=(SURFACE_TAG,)),
                        ]
                    if has_bd:
                        bd_tk = _to_tk_fill(bd)
                        self.ns_border_rects = [
                            canvas.create_rectangle(x1, 0, x2, bw_i, fill=bd_tk, width=0, outline="", tags=(SURFACE_TAG,)),
                            canvas.create_rectangle(x1, h - bw_i, x2, h, fill=bd_tk, width=0, outline="", tags=(SURFACE_TAG,)),
                            canvas.create_rectangle(0, y1, bw_i, y2, fill=bd_tk, width=0, outline="", tags=(SURFACE_TAG,)),
                            canvas.create_rectangle(w - bw_i, y1, w, y2, fill=bd_tk, width=0, outline="", tags=(SURFACE_TAG,)),
                        ]
                    canvas.tag_lower(SURFACE_TAG)
                    self.ns_active = True

                self.ns_style_key = style_key
                self.ns_csize = csize
                self.ns_bw_i = bw_i
            else:
                # Ultra-fast resize-only path: just move existing canvas items
                if self.ns_corners is not None:
                    tk_call(canvas_w, "coords", self.ns_corners[1], x2, 0)
                    tk_call(canvas_w, "coords", self.ns_corners[2], x2, y2)
                    tk_call(canvas_w, "coords", self.ns_corners[3], 0, y2)
                if self.ns_fill_rects is not None:
                    tk_call(canvas_w, "coords", self.ns_fill_rects[0], bw_i, y1, w - bw_i, y2)
                    tk_call(canvas_w, "coords", self.ns_fill_rects[1], x1, bw_i, x2, y1)
                    tk_call(canvas_w, "coords", self.ns_fill_rects[2], x1, y2, x2, h - bw_i)
                if self.ns_border_rects is not None:
                    tk_call(canvas_w, "coords", self.ns_border_rects[0], x1, 0, x2, bw_i)
                    tk_call(canvas_w, "coords", self.ns_border_rects[1], x1, h - bw_i, x2, h)
                    tk_call(canvas_w, "coords", self.ns_border_rects[2], 0, y1, bw_i, y2)
                    tk_call(canvas_w, "coords", self.ns_border_rects[3], w - bw_i, y1, w, y2)

        self.renderer.set_logical_size(w, h)
        self.surface_initialized = True
        if _profiling_enabled:
            _prof_render_calls += 1

    def ensure_surface(self, canvas: tk.Canvas, orig_itemconfig: Any = None) -> bool:
        """Ensure the fallback full-frame PhotoImage and canvas image item exist."""
        created = False
        w, h = self.width, self.height
        cap_w, cap_h = self.photo_cap_size
        need_new_photo = (self.photo is None or w > cap_w or h > cap_h)
        new_cap_w, new_cap_h = cap_w, cap_h

        if need_new_photo:
            new_cap_w = _calc_photo_capacity(w, cap_w) if w > cap_w else cap_w
            new_cap_h = _calc_photo_capacity(h, cap_h) if h > cap_h else cap_h
            self.photo_shrink_streak = 0
        elif _should_shrink_axis(w, cap_w) or _should_shrink_axis(h, cap_h):
            self.photo_shrink_streak += 1
            if self.photo_shrink_streak >= _SHRINK_HYSTERESIS_FRAMES:
                new_cap_w = _calc_photo_shrink_capacity(w) if _should_shrink_axis(w, cap_w) else cap_w
                new_cap_h = _calc_photo_shrink_capacity(h) if _should_shrink_axis(h, cap_h) else cap_h
                need_new_photo = (new_cap_w < cap_w or new_cap_h < cap_h)
                self.photo_shrink_streak = 0
        else:
            self.photo_shrink_streak = 0

        if need_new_photo:
            global _prof_photo_realloc_count, _prof_photo_create_ns
            t0 = time.perf_counter_ns() if _profiling_enabled else 0
            self.photo = _get_tk().PhotoImage(master=canvas, width=new_cap_w, height=new_cap_h)
            self.photo_name = str(self.photo)
            self.photo_cap_size = (new_cap_w, new_cap_h)
            self.last_blit_size = (0, 0)
            self.last_key = None
            if self.image_item_id is not None:
                if orig_itemconfig is not None:
                    orig_itemconfig(canvas, self.image_item_id, image=self.photo)
                else:
                    canvas.itemconfig(self.image_item_id, image=self.photo)
            if _profiling_enabled:
                _prof_photo_realloc_count += 1
                _prof_photo_create_ns += time.perf_counter_ns() - t0

        if self.image_item_id is None:
            existing = canvas.find_withtag(SURFACE_TAG)
            if existing:
                self.image_item_id = existing[0]
            else:
                self.image_item_id = canvas.create_image(
                    0,
                    0,
                    image=self.photo,
                    anchor="nw",
                    tags=(SURFACE_TAG,),
                )
                canvas.tag_lower(SURFACE_TAG)
                created = True

        self.surface_initialized = True
        return created

    def schedule_render(self, canvas: tk.Canvas, orig_itemconfig: Any = None) -> None:
        """Schedule a coalesced render on idle, or render immediately if coalescing is off."""
        if orig_itemconfig is not None:
            self.orig_itemconfig = orig_itemconfig
        if not _coalescing_enabled:
            self.dirty = False
            self.render_and_blit(canvas, orig_itemconfig=orig_itemconfig)
            return

        self.dirty = True
        interp = self.interp_addr
        bucket = _dirty_by_interp.get(interp)
        if bucket is None:
            bucket = weakref.WeakSet()
            _dirty_by_interp[interp] = bucket
        bucket.add(self)

        if interp not in _scheduled_after:
            def _flush() -> None:
                flush_pending(interp)

            after_id = canvas.after_idle(_flush)
            _scheduled_after[interp] = (weakref.ref(canvas), after_id)

    def render_and_blit(self, canvas: tk.Canvas, orig_itemconfig: Any = None) -> None:
        """Render the current primitive via 9-slice canvas items or the C++20 SDF fallback."""
        global _prof_raster_call_ns, _prof_blit_call_ns, _prof_render_calls, _prof_cache_hits
        if self.width <= 0 or self.height <= 0:
            return

        bg = resolve_color(canvas, self.bg_color, "#00000000")
        unpremult = _is_transparent_color(bg)

        t_raster_start = 0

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
            if (
                key == self.last_key
                and (self.ns_active or (self.image_item_id is not None and self.photo_shrink_streak == 0))
            ):
                if _profiling_enabled:
                    _prof_cache_hits += 1
                return

            r = max(0.0, min(self.corner_radius, min(self.width, self.height) * 0.5))
            bw = max(0.0, min(self.border_width, min(self.width, self.height) * 0.5))
            csize = 0 if r <= 0.0 else max(1, int(math.ceil(max(r, bw))))
            can_9slice = (
                not self.has_bg_corners
                and _is_tk_rect_compatible(fg)
                and _is_tk_rect_compatible(bd)
                and (r <= 0.0 or (self.width >= 2 * csize and self.height >= 2 * csize))
            )
            if can_9slice:
                self._render_rect_9slice(
                    canvas,
                    self.width,
                    self.height,
                    r,
                    bw,
                    fg,
                    bd,
                    bg,
                    c_tl,
                    c_tr,
                    c_br,
                    c_bl,
                    unpremult,
                    orig_itemconfig=orig_itemconfig,
                )
                self.last_key = key
                return

            if self.ns_active:
                self._clear_9slice_items(canvas)
            self.ensure_surface(canvas, orig_itemconfig=orig_itemconfig)
            if _profiling_enabled:
                t_raster_start = time.perf_counter_ns()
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
                if _profiling_enabled:
                    _prof_cache_hits += 1
                return
            if self.ns_active:
                self._clear_9slice_items(canvas)
            self.ensure_surface(canvas, orig_itemconfig=orig_itemconfig)
            if _profiling_enabled:
                t_raster_start = time.perf_counter_ns()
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
                if _profiling_enabled:
                    _prof_cache_hits += 1
                return
            if self.ns_active:
                self._clear_9slice_items(canvas)
            self.ensure_surface(canvas, orig_itemconfig=orig_itemconfig)
            if _profiling_enabled:
                t_raster_start = time.perf_counter_ns()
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
                if _profiling_enabled:
                    _prof_cache_hits += 1
                return
            if self.ns_active:
                self._clear_9slice_items(canvas)
            self.ensure_surface(canvas, orig_itemconfig=orig_itemconfig)
            if _profiling_enabled:
                t_raster_start = time.perf_counter_ns()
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
                if _profiling_enabled:
                    _prof_cache_hits += 1
                return
            if self.ns_active:
                self._clear_9slice_items(canvas)
            self.ensure_surface(canvas, orig_itemconfig=orig_itemconfig)
            if _profiling_enabled:
                t_raster_start = time.perf_counter_ns()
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

        if _profiling_enabled:
            t_after_raster = time.perf_counter_ns()
            _prof_raster_call_ns += t_after_raster - t_raster_start
            _prof_render_calls += 1
            self.renderer.blit_to_photo(self.interp_addr, self.photo_name, 0, 0, 0, 0)
            _prof_blit_call_ns += time.perf_counter_ns() - t_after_raster
        else:
            self.renderer.blit_to_photo(self.interp_addr, self.photo_name, 0, 0, 0, 0)
        self.last_blit_size = (self.width, self.height)
        self.last_key = key


def _ensure_interp_cleanup(canvas: Any, interp_addr: int) -> None:
    """Register per-interpreter cleanup on root destruction/GC (idempotent per live root)."""
    if interp_addr in _interp_tokens:
        return
    token = object()
    _interp_tokens[interp_addr] = token
    try:
        root = canvas._root()
    except Exception:
        root = None
    if root is None:
        return

    try:
        _interp_finalizers[interp_addr] = weakref.finalize(
            root, clear_interp_state, interp_addr, token
        )
    except TypeError:
        pass

    root_w = getattr(root, "_w", None)
    if root_w is not None:
        try:
            def _on_root_destroy(w_name: str) -> None:
                if w_name == root_w:
                    clear_interp_state(interp_addr, token)

            cmd_name = root.register(_on_root_destroy)
            root.tk.call("bind", root_w, "<Destroy>", f"+{cmd_name} %W")
        except Exception:
            pass


def clear_interp_state(interp_addr: int, expected_token: object | None = None) -> None:
    """Release all caches, pending renders, and Renderer instances for one Tcl interpreter."""
    if expected_token is not None and _interp_tokens.get(interp_addr) is not expected_token:
        return
    _interp_tokens.pop(interp_addr, None)
    fin = _interp_finalizers.pop(interp_addr, None)
    if fin is not None:
        fin.detach()
    scheduled = _scheduled_after.pop(interp_addr, None)
    if scheduled is not None:
        canvas_ref, after_id = scheduled
        canvas = canvas_ref()
        if canvas is not None:
            try:
                canvas.after_cancel(after_id)
            except Exception:
                pass
    _dirty_by_interp.pop(interp_addr, None)
    _corner_photo_cache.pop(interp_addr, None)
    _corner_renderers.pop(interp_addr, None)


def get_state(canvas: Any) -> CanvasRenderState | None:
    return _canvas_states.get(canvas)


def get_or_create_state(canvas: Any) -> CanvasRenderState:
    state = _canvas_states.get(canvas)
    if state is None:
        state = CanvasRenderState(canvas)
        _canvas_states[canvas] = state
        _ensure_interp_cleanup(canvas, state.interp_addr)
    return state


def clear_all_states() -> None:
    for canvas_ref, after_id in list(_scheduled_after.values()):
        canvas = canvas_ref()
        if canvas is not None:
            try:
                canvas.after_cancel(after_id)
            except Exception:
                pass
    for fin in list(_interp_finalizers.values()):
        fin.detach()
    _interp_finalizers.clear()
    _interp_tokens.clear()
    _scheduled_after.clear()
    _dirty_by_interp.clear()
    _corner_photo_cache.clear()
    _corner_renderers.clear()
    _canvas_states.clear()


atexit.register(clear_all_states)
