"""Reversible, idempotent, version-resilient monkey-patching for CustomTkinter."""

from __future__ import annotations

import math
import warnings
import weakref
from typing import Any, Literal

from .bridge import clear_all_states, get_or_create_state, get_state
from .compat import (
    CompatibilityReport,
    IncompatibleCTkError,
    probe_compatibility,
)

OnIncompatiblePolicy = Literal["warn", "raise", "silent"]

_patched: bool = False
_originals: dict[str, tuple[Any, str, Any]] = {}
_target_classes: dict[str, Any] = {}
_runtime_warned_hooks: set[str] = set()
_last_report: CompatibilityReport | None = None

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
    """Return True if CustomTkinter is currently patched with ctk-boost."""
    return _patched


def check_compatibility() -> CompatibilityReport:
    """Inspect the installed CustomTkinter without modifying it."""
    report, _, _ = probe_compatibility()
    return report


def _emit_policy(report: CompatibilityReport, on_incompatible: OnIncompatiblePolicy) -> None:
    if on_incompatible == "silent":
        return

    if on_incompatible == "raise":
        if report.import_error is not None:
            raise IncompatibleCTkError(report.import_error, report=report)
        if not report.critical_ok:
            details = "; ".join(
                f"{k}: {v}" for k, v in report.skipped_hooks.items() if k.startswith("CTkCanvas.")
            )
            raise IncompatibleCTkError(
                f"Critical CustomTkinter hooks are incompatible: {details}",
                report=report,
            )
        if report.skipped_hooks:
            details = "; ".join(f"{k}: {v}" for k, v in report.skipped_hooks.items())
            raise IncompatibleCTkError(
                f"Incompatible CustomTkinter hooks detected: {details}",
                report=report,
            )
        return

    for message in report.warnings:
        warnings.warn(f"ctk-boost: {message}", RuntimeWarning, stacklevel=3)


def _warn_runtime_once(hook_name: str, exc: Exception) -> None:
    if hook_name not in _runtime_warned_hooks:
        _runtime_warned_hooks.add(hook_name)
        warnings.warn(
            f"ctk-boost: runtime fallback on {hook_name} due to unexpected error: {exc}",
            RuntimeWarning,
            stacklevel=3,
        )


def _coerce_options(cnf: Any, kw: dict[str, Any]) -> dict[str, Any]:
    if isinstance(cnf, dict):
        merged = dict(cnf)
        merged.update(kw)
        return merged
    return kw


def _coerce_itemconfig_options(args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
    if args and isinstance(args[0], dict):
        return _coerce_options(args[0], kwargs)
    return kwargs


def _prepare_geometry(self: Any, width: float | int, height: float | int) -> tuple[int, int]:
    w = float(width)
    h = float(height)
    if not (math.isfinite(w) and math.isfinite(h)):
        raise ValueError("Non-finite geometry")
    if self._round_width_to_even_numbers:
        w = math.floor(w / 2.0) * 2.0
    if self._round_height_to_even_numbers:
        h = math.floor(h / 2.0) * 2.0
    return int(round(w)), int(round(h))


_TAG_GROUP_RECT = 1
_TAG_GROUP_PROGRESS = 2
_TAG_GROUP_SLIDER = 4
_TAG_GROUP_SCROLLBAR = 8
_TAG_GROUP_VSPLIT = 16
_TAG_GROUP_BG_CORNERS = 32


def _clear_legacy_tags(
    canvas: Any,
    tags: tuple[str, ...],
    state: Any = None,
    group_bit: int = 0,
) -> None:
    if state is not None and group_bit and (state.legacy_tags_cleared & group_bit):
        return
    for tag in tags:
        if canvas.find_withtag(tag):
            canvas.delete(tag)
    if state is not None and group_bit:
        state.legacy_tags_cleared |= group_bit


def _capture_bg(canvas: Any, state: Any) -> None:
    if state.bg_color == "#00000000":
        try:
            bg = canvas.cget("bg")
            if bg:
                state.bg_color = bg
        except Exception:
            pass


def _install_fast_base_configure(widget: Any) -> None:
    """Replace CTkBaseClass's slow tkinter._substitute <Configure> binding with a raw-Tcl %w %h callback."""
    wref = weakref.ref(widget)

    def _fast_configure(w_str: str, h_str: str) -> None:
        self = wref()
        if self is None:
            return
        w = int(w_str)
        h = int(h_str)
        rev_w = self._reverse_widget_scaling(w)
        rev_h = self._reverse_widget_scaling(h)
        if round(self._current_width) != round(rev_w) or round(self._current_height) != round(rev_h):
            self._current_width = rev_w
            self._current_height = rev_h
            self._draw(no_color_updates=True)

    cmd_name = widget.register(_fast_configure)
    widget.tk.call("bind", widget._w, "<Configure>", f"{cmd_name} %w %h")


def _install_fast_toplevel_configure(widget: Any) -> None:
    """Replace CTk/CTkToplevel's <Configure> binding, filtering bubbled child events in Tcl."""
    wref = weakref.ref(widget)
    widget_path = widget._w

    def _fast_toplevel_configure() -> None:
        self = wref()
        if self is None:
            return
        self._update_dimensions_event(None)

    cmd_name = widget.register(_fast_toplevel_configure)
    escaped_path = widget_path.replace("\\", "\\\\").replace('"', '\\"')
    widget.tk.call("bind", widget_path, "<Configure>", f'if {{"%W" eq "{escaped_path}"}} {{{cmd_name}}}')


def _is_contract_error(exc: Exception) -> bool:
    return isinstance(exc, (AttributeError, TypeError))


def patch(on_incompatible: OnIncompatiblePolicy = "warn") -> CompatibilityReport:
    """Monkey-patch CustomTkinter DrawEngine and CTkCanvas to use Blend2D.

    Idempotent: calling multiple times will not double-wrap methods.

    Parameters
    ----------
    on_incompatible:
        - ``"warn"`` (default): emit warnings, abort cleanly if critical
          ``CTkCanvas`` hooks fail, otherwise patch compatible ``DrawEngine``
          methods and skip incompatible ones.
        - ``"raise"``: raise :class:`IncompatibleCTkError` if CustomTkinter
          cannot be imported or any probed hook is incompatible.
        - ``"silent"``: apply the same partial/critical fallback without
          emitting warnings.
    """
    global _patched, _last_report
    if on_incompatible not in ("warn", "raise", "silent"):
        raise ValueError(
            f"Invalid on_incompatible policy {on_incompatible!r}; "
            "expected 'warn', 'raise', or 'silent'"
        )

    if _patched:
        if _last_report is not None:
            return _last_report
        report, _, _ = probe_compatibility()
        return report

    report, ctk_canvas, draw_engine = probe_compatibility()

    # Handle policy before touching any class attributes.
    if on_incompatible == "raise" and (
        report.import_error is not None or not report.critical_ok or report.skipped_hooks
    ):
        _emit_policy(report, on_incompatible)

    if report.import_error is not None or not report.critical_ok or not report.can_patch:
        _emit_policy(report, on_incompatible)
        _last_report = report
        return report

    _emit_policy(report, on_incompatible)

    compatible = set(report.compatible_hooks)
    patched_hooks: list[str] = []

    orig_itemconfig = ctk_canvas.itemconfig
    orig_itemconfigure = ctk_canvas.itemconfigure
    orig_configure = ctk_canvas.configure
    orig_config = ctk_canvas.config

    def _save_and_set(owner: Any, attr_name: str, wrapper: Any) -> None:
        key = f"{owner.__name__}.{attr_name}"
        _originals[key] = (owner, attr_name, getattr(owner, attr_name))
        setattr(owner, attr_name, wrapper)
        patched_hooks.append(key)

    def _make_itemconfig_wrapper(orig_fn: Any, hook_name: str):
        def patched_itemconfig(self: Any, tag_or_id: Any, *args: Any, **kwargs: Any) -> Any:
            try:
                state = get_state(self)
                if state is not None and tag_or_id in _MANAGED_TAGS:
                    opts = _coerce_itemconfig_options(args, kwargs)
                    color = opts.get("fill", opts.get("outline"))
                    if color is not None:
                        if tag_or_id == "inner_parts":
                            state.fg_color = color
                        elif tag_or_id == "border_parts":
                            state.border_color = color
                        elif tag_or_id == "progress_parts":
                            state.progress_color = color
                        elif tag_or_id == "slider_parts":
                            state.slider_color = color
                        elif tag_or_id == "scrollbar_parts":
                            state.scrollbar_color = color
                        elif tag_or_id == "inner_parts_left":
                            state.left_fg_color = color
                        elif tag_or_id == "border_parts_left":
                            state.left_border_color = color
                        elif tag_or_id == "inner_parts_right":
                            state.right_fg_color = color
                        elif tag_or_id == "border_parts_right":
                            state.right_border_color = color
                        elif tag_or_id == "background_corner_top_left":
                            state.has_bg_corners = True
                            state.bg_corner_tl = color
                        elif tag_or_id == "background_corner_top_right":
                            state.has_bg_corners = True
                            state.bg_corner_tr = color
                        elif tag_or_id == "background_corner_bottom_right":
                            state.has_bg_corners = True
                            state.bg_corner_br = color
                        elif tag_or_id == "background_corner_bottom_left":
                            state.has_bg_corners = True
                            state.bg_corner_bl = color
                        state.schedule_render(self, orig_itemconfig=orig_itemconfig)
                    return None
            except Exception as exc:
                if _is_contract_error(exc):
                    _warn_runtime_once(hook_name, exc)
            return orig_fn(self, tag_or_id, *args, **kwargs)

        return patched_itemconfig

    def _make_configure_wrapper(orig_fn: Any, hook_name: str):
        def patched_configure(self: Any, cnf: Any = None, **kw: Any) -> Any:
            res = orig_fn(self, cnf, **kw)
            try:
                state = get_state(self)
                if state is not None:
                    opts = _coerce_options(cnf, kw)
                    bg = opts.get("bg", opts.get("background"))
                    if bg is not None:
                        state.bg_color = bg
                        state.schedule_render(self, orig_itemconfig=orig_itemconfig)
            except Exception as exc:
                if _is_contract_error(exc):
                    _warn_runtime_once(hook_name, exc)
            return res

        return patched_configure

    _save_and_set(
        ctk_canvas,
        "itemconfig",
        _make_itemconfig_wrapper(orig_itemconfig, "CTkCanvas.itemconfig"),
    )
    _save_and_set(
        ctk_canvas,
        "itemconfigure",
        _make_itemconfig_wrapper(orig_itemconfigure, "CTkCanvas.itemconfigure"),
    )
    _save_and_set(
        ctk_canvas,
        "configure",
        _make_configure_wrapper(orig_configure, "CTkCanvas.configure"),
    )
    _save_and_set(
        ctk_canvas,
        "config",
        _make_configure_wrapper(orig_config, "CTkCanvas.config"),
    )

    if "DrawEngine.draw_background_corners" in compatible:
        orig_draw_bg_corners = draw_engine.draw_background_corners

        def patched_draw_background_corners(
            self: Any,
            width: float | int,
            height: float | int,
        ) -> bool:
            try:
                canvas = self._canvas
                if not canvas.winfo_exists():
                    return False
                state = get_or_create_state(canvas)
                _clear_legacy_tags(
                    canvas,
                    (
                        "background_parts",
                        "background_corner_top_left",
                        "background_corner_top_right",
                        "background_corner_bottom_right",
                        "background_corner_bottom_left",
                    ),
                    state=state,
                    group_bit=_TAG_GROUP_BG_CORNERS,
                )
                was_enabled = state.has_bg_corners
                state.has_bg_corners = True
                return not was_enabled
            except Exception as exc:
                if _is_contract_error(exc):
                    _warn_runtime_once("DrawEngine.draw_background_corners", exc)
                return orig_draw_bg_corners(self, width, height)

        _save_and_set(draw_engine, "draw_background_corners", patched_draw_background_corners)

    if "DrawEngine.draw_rounded_rect_with_border" in compatible:
        orig_draw_rect = draw_engine.draw_rounded_rect_with_border

        def patched_draw_rounded_rect_with_border(
            self: Any,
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
                    safe_r = r if math.isfinite(r) else 0.0
                    safe_bw = bw if math.isfinite(bw) else 0.0
                    return orig_draw_rect(
                        self, width, height, safe_r, safe_bw, overwrite_preferred_drawing_method
                    )
                canvas = self._canvas
                state = get_or_create_state(canvas)
                _clear_legacy_tags(canvas, ("border_parts", "inner_parts"), state=state, group_bit=_TAG_GROUP_RECT)
                state.mode = "rect"
                state.width = iw
                state.height = ih
                state.corner_radius = max(0.0, min(r, min(iw, ih) * 0.5))
                state.border_width = max(0.0, bw)
                _capture_bg(canvas, state)

                created = not state.surface_initialized
                if created:
                    state.surface_initialized = True
                if state.fg_color is not None:
                    state.schedule_render(canvas, orig_itemconfig=orig_itemconfig)
                return created
            except Exception as exc:
                if _is_contract_error(exc):
                    _warn_runtime_once("DrawEngine.draw_rounded_rect_with_border", exc)
                return orig_draw_rect(
                    self, width, height, corner_radius, border_width, overwrite_preferred_drawing_method
                )

        _save_and_set(
            draw_engine, "draw_rounded_rect_with_border", patched_draw_rounded_rect_with_border
        )

    if "DrawEngine.draw_rounded_progress_bar_with_border" in compatible:
        orig_draw_progress = draw_engine.draw_rounded_progress_bar_with_border

        def patched_draw_rounded_progress_bar_with_border(
            self: Any,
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
                if (
                    not (math.isfinite(r) and math.isfinite(bw) and math.isfinite(v1) and math.isfinite(v2))
                    or iw <= 0
                    or ih <= 0
                ):
                    return orig_draw_progress(
                        self, width, height, corner_radius, border_width, progress_value_1, progress_value_2, orientation
                    )
                canvas = self._canvas
                state = get_or_create_state(canvas)
                _clear_legacy_tags(canvas, ("border_parts", "inner_parts", "progress_parts"), state=state, group_bit=_TAG_GROUP_PROGRESS)
                state.mode = "progress"
                state.width = iw
                state.height = ih
                state.corner_radius = max(0.0, min(r, min(iw, ih) * 0.5))
                state.border_width = max(0.0, bw)
                state.progress_value_1 = v1
                state.progress_value_2 = v2
                state.orientation = str(orientation)
                _capture_bg(canvas, state)

                created = not state.surface_initialized
                if created:
                    state.surface_initialized = True
                if state.fg_color is not None or state.progress_color is not None:
                    state.schedule_render(canvas, orig_itemconfig=orig_itemconfig)
                return created
            except Exception as exc:
                if _is_contract_error(exc):
                    _warn_runtime_once("DrawEngine.draw_rounded_progress_bar_with_border", exc)
                return orig_draw_progress(
                    self, width, height, corner_radius, border_width, progress_value_1, progress_value_2, orientation
                )

        _save_and_set(
            draw_engine,
            "draw_rounded_progress_bar_with_border",
            patched_draw_rounded_progress_bar_with_border,
        )

    if "DrawEngine.draw_rounded_slider_with_border_and_button" in compatible:
        orig_draw_slider = draw_engine.draw_rounded_slider_with_border_and_button

        def patched_draw_rounded_slider_with_border_and_button(
            self: Any,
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
                    return orig_draw_slider(
                        self, width, height, corner_radius, border_width, button_length, button_corner_radius, slider_value, orientation
                    )
                canvas = self._canvas
                state = get_or_create_state(canvas)
                _clear_legacy_tags(canvas, ("border_parts", "inner_parts", "progress_parts", "slider_parts"), state=state, group_bit=_TAG_GROUP_SLIDER)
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

                created = not state.surface_initialized
                if created:
                    state.surface_initialized = True
                if state.fg_color is not None or state.slider_color is not None:
                    state.schedule_render(canvas, orig_itemconfig=orig_itemconfig)
                return created
            except Exception as exc:
                if _is_contract_error(exc):
                    _warn_runtime_once("DrawEngine.draw_rounded_slider_with_border_and_button", exc)
                return orig_draw_slider(
                    self, width, height, corner_radius, border_width, button_length, button_corner_radius, slider_value, orientation
                )

        _save_and_set(
            draw_engine,
            "draw_rounded_slider_with_border_and_button",
            patched_draw_rounded_slider_with_border_and_button,
        )

    if "DrawEngine.draw_rounded_scrollbar" in compatible:
        orig_draw_scrollbar = draw_engine.draw_rounded_scrollbar

        def patched_draw_rounded_scrollbar(
            self: Any,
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
                    return orig_draw_scrollbar(
                        self, width, height, corner_radius, border_spacing, start_value, end_value, orientation
                    )
                canvas = self._canvas
                state = get_or_create_state(canvas)
                _clear_legacy_tags(canvas, ("border_parts", "scrollbar_parts"), state=state, group_bit=_TAG_GROUP_SCROLLBAR)
                state.mode = "scrollbar"
                state.width = iw
                state.height = ih
                state.corner_radius = max(0.0, min(r, min(iw, ih) * 0.5))
                state.border_spacing = max(0.0, bs)
                state.start_value = sv
                state.end_value = ev
                state.orientation = str(orientation)
                _capture_bg(canvas, state)

                created = not state.surface_initialized
                if created:
                    state.surface_initialized = True
                if state.scrollbar_color is not None:
                    state.schedule_render(canvas, orig_itemconfig=orig_itemconfig)
                return created
            except Exception as exc:
                if _is_contract_error(exc):
                    _warn_runtime_once("DrawEngine.draw_rounded_scrollbar", exc)
                return orig_draw_scrollbar(
                    self, width, height, corner_radius, border_spacing, start_value, end_value, orientation
                )

        _save_and_set(draw_engine, "draw_rounded_scrollbar", patched_draw_rounded_scrollbar)

    if "DrawEngine.draw_rounded_rect_with_border_vertical_split" in compatible:
        orig_draw_vsplit = draw_engine.draw_rounded_rect_with_border_vertical_split

        def patched_draw_rounded_rect_with_border_vertical_split(
            self: Any,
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
                    return orig_draw_vsplit(
                        self, width, height, corner_radius, border_width, left_section_width
                    )
                canvas = self._canvas
                state = get_or_create_state(canvas)
                _clear_legacy_tags(
                    canvas,
                    ("border_parts_left", "inner_parts_left", "border_parts_right", "inner_parts_right"),
                    state=state,
                    group_bit=_TAG_GROUP_VSPLIT,
                )
                state.mode = "vsplit"
                state.width = iw
                state.height = ih
                state.corner_radius = max(0.0, min(r, min(iw, ih) * 0.5))
                state.border_width = max(0.0, bw)
                state.left_section_width = lsw
                _capture_bg(canvas, state)

                created = not state.surface_initialized
                if created:
                    state.surface_initialized = True
                if state.left_fg_color is not None or state.right_fg_color is not None:
                    state.schedule_render(canvas, orig_itemconfig=orig_itemconfig)
                return created
            except Exception as exc:
                if _is_contract_error(exc):
                    _warn_runtime_once("DrawEngine.draw_rounded_rect_with_border_vertical_split", exc)
                return orig_draw_vsplit(
                    self, width, height, corner_radius, border_width, left_section_width
                )

        _save_and_set(
            draw_engine,
            "draw_rounded_rect_with_border_vertical_split",
            patched_draw_rounded_rect_with_border_vertical_split,
        )

    # 80/20 event-overhead bypass (inspired by ../tkblend's native event handler):
    # replace CustomTkinter's <Configure> bindings with raw-Tcl callbacks that skip
    # tkinter._substitute (19-field Event construction) and filter bubbled child
    # events in Tcl for CTk/CTkToplevel.
    try:
        import customtkinter as _ctk  # type: ignore

        ctk_base = getattr(_ctk.windows.widgets.core_widget_classes, "CTkBaseClass", None)
        if ctk_base is not None and hasattr(ctk_base, "__init__"):
            orig_base_init = ctk_base.__init__

            def patched_base_init(self: Any, *args: Any, **kwargs: Any) -> Any:
                res = orig_base_init(self, *args, **kwargs)
                try:
                    _install_fast_base_configure(self)
                except Exception:
                    pass
                return res

            _save_and_set(ctk_base, "__init__", patched_base_init)

        for cls_name in ("CTk", "CTkToplevel"):
            cls = getattr(_ctk, cls_name, None)
            if cls is not None and hasattr(cls, "__init__"):
                orig_cls_init = cls.__init__

                def _make_toplevel_init(orig_fn: Any):
                    def patched_toplevel_init(self: Any, *args: Any, **kwargs: Any) -> Any:
                        res = orig_fn(self, *args, **kwargs)
                        try:
                            _install_fast_toplevel_configure(self)
                        except Exception:
                            pass
                        return res

                    return patched_toplevel_init

                _save_and_set(cls, "__init__", _make_toplevel_init(orig_cls_init))

        # CTkScrollbar binds <Button-1> via tag_bind on "border_parts" and "scrollbar_parts"
        # which are removed when draw_rounded_scrollbar renders to a single surface image.
        # Bind <Button-1> directly on the canvas so clicking/dragging initializes
        # _motion_center_offset and preserves thumb-grab offset vs track-jump behavior.
        ctk_scrollbar = getattr(_ctk, "CTkScrollbar", None)
        if ctk_scrollbar is not None and hasattr(ctk_scrollbar, "_create_bindings"):
            orig_sb_create_bindings = ctk_scrollbar._create_bindings

            def patched_scrollbar_create_bindings(self: Any, sequence: str | None = None) -> Any:
                res = orig_sb_create_bindings(self, sequence)
                if sequence is None or sequence == "<Button-1>":
                    if not hasattr(self, "_motion_center_offset"):
                        self._motion_center_offset = 0

                    def _on_scrollbar_button1(event: Any) -> None:
                        scaled_bs = self._apply_widget_scaling(self._border_spacing)
                        if self._orientation == "vertical":
                            scaled_len = self._apply_widget_scaling(self._current_height)
                            pos = event.y
                        else:
                            scaled_len = self._apply_widget_scaling(self._current_width)
                            pos = event.x
                        track = scaled_len - 2 * scaled_bs
                        if track > 0:
                            start_v, end_v = self._get_scrollbar_values_for_minimum_pixel_size()
                            thumb_start = scaled_bs + start_v * track
                            thumb_end = scaled_bs + end_v * track
                            if thumb_start <= pos <= thumb_end:
                                self._clicked_scrollbar(event)
                                return
                        self._clicked(event)

                    self._canvas.bind("<Button-1>", _on_scrollbar_button1)
                return res

            _save_and_set(ctk_scrollbar, "_create_bindings", patched_scrollbar_create_bindings)
    except Exception:
        pass

    _target_classes["CTkCanvas"] = ctk_canvas
    _target_classes["DrawEngine"] = draw_engine
    _patched = True

    final_report = CompatibilityReport(
        ctk_version=report.ctk_version,
        in_tested_range=report.in_tested_range,
        critical_ok=report.critical_ok,
        compatible_hooks=report.compatible_hooks,
        skipped_hooks=report.skipped_hooks,
        patched_hooks=tuple(patched_hooks),
        warnings=report.warnings,
        import_error=report.import_error,
    )
    _last_report = final_report
    return final_report


def unpatch() -> None:
    """Restore original CustomTkinter DrawEngine and CTkCanvas methods."""
    global _patched, _last_report
    if not _patched:
        return

    for owner, attr_name, orig_fn in _originals.values():
        setattr(owner, attr_name, orig_fn)

    _originals.clear()
    _target_classes.clear()
    _runtime_warned_hooks.clear()
    clear_all_states()
    _patched = False
    _last_report = None
