"""Adversarial & high-coverage Red-phase test suite for ctk_boost (Python + _ctk_boost bindings)."""

from __future__ import annotations

import math
import threading
import tkinter as tk
import warnings
from typing import Any

import customtkinter as ctk
import pytest
from customtkinter.windows.widgets.core_rendering import CTkCanvas, DrawEngine

import ctk_boost
from ctk_boost import bridge, compat, patcher
from ctk_boost import _ctk_boost


def _read_bgra(buf: memoryview, stride: int, x: int, y: int) -> tuple[int, int, int, int]:
    off = y * stride + x * 4
    return (buf[off + 2], buf[off + 1], buf[off], buf[off + 3])


@pytest.fixture
def clean_patch():
    if ctk_boost.is_patched():
        ctk_boost.unpatch()
    bridge.set_coalescing_enabled(True)
    bridge.set_profiling_enabled(False)
    bridge.reset_profile_stats()
    yield ctk_boost
    if ctk_boost.is_patched():
        ctk_boost.unpatch()
    bridge.set_coalescing_enabled(True)
    bridge.set_profiling_enabled(False)
    bridge.clear_all_states()


@pytest.fixture(scope="module")
def ctk_root():
    root = ctk.CTk()
    root.withdraw()
    yield root
    root.destroy()


# =============================================================================
# 1. _ctk_boost Native Bindings — Adversarial & Exact Contract Tests
# =============================================================================
def test_bindings_stats_and_corner_rendering():
    _ctk_boost.reset_render_stats()
    r = _ctk_boost.Renderer()
    assert r.render_count == 0
    assert r.realloc_count == 0
    assert r.last_raster_ns == 0
    assert r.total_raster_ns == 0

    assert r.render_rounded_rect_corner(
        size=16,
        corner_index=0,
        radius=12.0,
        border_width=2.0,
        fill_color="#00ff00",
        border_color="#ff0000",
        bg_color="#0000ff",
        scale=1.0,
        unpremultiply_alpha=False,
    ) is True
    mv = r.buffer()
    assert _read_bgra(mv, r.stride, 0, 0) == (0, 0, 255, 255)
    assert _read_bgra(mv, r.stride, 15, 15) == (0, 255, 0, 255)
    assert r.render_count == 1
    assert r.realloc_count == 1
    assert r.total_raster_ns >= r.last_raster_ns

    stats = _ctk_boost.get_render_stats()
    assert stats["render_count"] == 1
    assert stats["realloc_count"] == 1

    r.reset_stats()
    assert r.render_count == 0
    assert r.realloc_count == 0

    with pytest.raises(ValueError, match="positive integer"):
        r.render_rounded_rect_corner(0, 0, 8.0)
    with pytest.raises(ValueError, match="0..3"):
        r.render_rounded_rect_corner(16, 4, 8.0)
    with pytest.raises(ValueError, match="fill_color"):
        r.render_rounded_rect(10, 10, fill_color="not-a-color")
    with pytest.raises(ValueError, match="positive integers"):
        r.render_progress_bar(0, 10)
    with pytest.raises(ValueError, match="positive integers"):
        r.render_slider(10, -2)
    with pytest.raises(ValueError, match="positive integers"):
        r.render_scrollbar(0, 0)
    with pytest.raises(ValueError, match="positive integers"):
        r.render_vertical_split_rect(-1, 20)


def test_bindings_blit_empty_renderer_raises(ctk_root):
    r = _ctk_boost.Renderer()
    interp_addr = int(ctk_root.tk.interpaddr())
    with pytest.raises(ValueError, match="empty"):
        r.blit_to_photo(interp_addr, "nonexistent", 0, 0)


def test_bindings_set_logical_size_invariant_red_phase():
    """RED-PHASE: set_logical_size must never allow width/height to exceed backing buffer capacity."""
    r = _ctk_boost.Renderer()
    assert r.render_rounded_rect(16, 16, 0.0, 0.0, "#112233", "#000000", "#000000") is True
    r.set_logical_size(100000, 100000)
    assert r.width <= r.cap_width, "width exceeded cap_width (OOB buffer view risk)"
    assert r.height <= r.cap_height, "height exceeded cap_height (OOB buffer view risk)"


def test_bindings_overflow_dimensions_red_phase():
    """RED-PHASE: Huge dimensions overflowing 32-bit stride/size must raise ValueError cleanly."""
    r = _ctk_boost.Renderer()
    with pytest.raises(ValueError):
        r.render_rounded_rect(2**30, 2, 0.0, 0.0, "#ffffff", "#000000", "#000000")


def test_bindings_parse_color_rejects_out_of_range_alpha_red_phase():
    """RED-PHASE: rgba() alpha outside [0.0, 1.0] should return None."""
    assert _ctk_boost.parse_color("rgba(10, 20, 30, 1.5)") is None
    assert _ctk_boost.parse_color("rgba(10, 20, 30, -0.25)") is None


# =============================================================================
# 2. bridge.py — Full Branch & Adversarial Coverage
# =============================================================================
def test_bridge_capacity_and_color_helpers():
    assert bridge._calc_photo_capacity(100, 256) == 256
    assert bridge._calc_photo_capacity(100, 0) == 128
    assert bridge._calc_photo_capacity(500, 0) == 640
    assert bridge._calc_photo_capacity(1200, 0) == 1216

    assert bridge._calc_photo_shrink_capacity(100) == 128
    assert bridge._calc_photo_shrink_capacity(500) == 640
    assert bridge._calc_photo_shrink_capacity(1200) == 1216

    assert bridge._should_shrink_axis(50, 512) is True
    assert bridge._should_shrink_axis(200, 512) is False
    assert bridge._should_shrink_axis(50, 256) is False

    assert bridge._is_transparent_color("transparent") is True
    assert bridge._is_transparent_color("#12345600") is True
    assert bridge._is_transparent_color("#123456ff") is False

    assert bridge._is_tk_rect_compatible("transparent") is True
    assert bridge._is_tk_rect_compatible("#ff0000") is True
    assert bridge._is_tk_rect_compatible("#ff000080") is False
    assert bridge._is_tk_rect_compatible("not-a-color") is False

    assert bridge._to_tk_fill("transparent") == ""
    assert bridge._to_tk_fill("#112233ff") == "#112233"
    assert bridge._to_tk_fill("#123f") == "#123"
    assert bridge._to_tk_fill("rgba(10, 20, 30, 0)") == ""
    assert bridge._to_tk_fill("rgb(10, 20, 30)") == "#0a141e"
    assert bridge._to_tk_fill("red") == "red"


def test_bridge_extract_interp_address_and_resolve_color(ctk_root):
    with pytest.raises(ValueError, match="None"):
        bridge.extract_interp_address(None)
    with pytest.raises(ValueError, match="NULL"):
        bridge.extract_interp_address(0)
    assert bridge.extract_interp_address(12345) == 12345

    class _WithInterp:
        def __init__(self, interp: int) -> None:
            self.interp = interp

    assert bridge.extract_interp_address(_WithInterp(999)) == 999
    with pytest.raises(ValueError, match="does not expose"):
        bridge.extract_interp_address(object())

    canvas = tk.Canvas(ctk_root, width=20, height=20)
    assert bridge.resolve_color(canvas, "") == "#00000000"
    assert bridge.resolve_color(canvas, "   ") == "#00000000"
    assert bridge.resolve_color(canvas, "transparent") == "transparent"
    assert bridge.resolve_color(canvas, "#123456") == "#123456"
    assert bridge.resolve_color(canvas, "rgba(1, 2, 3, 0.5)") == "rgba(1, 2, 3, 0.5)"
    # Named color cached hit
    c1 = bridge.resolve_color(canvas, "blue")
    c2 = bridge.resolve_color(canvas, "blue")
    assert c1 == c2 == "#0000ff"
    # Invalid color returns fallback
    assert bridge.resolve_color(canvas, "definitely_not_a_real_tk_color", "#abcdef") == "#abcdef"
    canvas.destroy()


def test_bridge_extract_interp_address_rejects_negative_red_phase():
    """RED-PHASE: Negative integers are invalid Tcl_Interp pointer addresses."""
    with pytest.raises(ValueError):
        bridge.extract_interp_address(-1)


def test_bridge_coalescing_flush_and_profiling(clean_patch, ctk_root):
    bridge.set_profiling_enabled(True)
    bridge.reset_profile_stats()

    canvas = CTkCanvas(ctk_root, width=80, height=60, bg="#111111", highlightthickness=0)
    state = bridge.get_or_create_state(canvas)
    state.mode = "rect"
    state.width = 80
    state.height = 60
    state.corner_radius = 8.0
    state.border_width = 2.0
    state.fg_color = "#224466"
    state.border_color = "#88aaee"
    state.bg_color = "#111111"

    # Schedule coalesced render, then disable coalescing -> triggers flush_pending()
    state.schedule_render(canvas)
    assert state.dirty is True
    bridge.set_coalescing_enabled(False)
    assert state.dirty is False

    # Re-render same key with profiling enabled -> hits cache
    state.render_and_blit(canvas)
    stats = bridge.get_profile_stats()
    assert stats["py_cache_hits"] >= 1

    # Flush unknown interp is a safe no-op
    bridge.flush_pending(interp_addr=999999999)

    # Flush with dirty=False entry skipped safely
    state.dirty = False
    bridge._dirty_by_interp[state.interp_addr] = {state}
    bridge.flush_pending(state.interp_addr)

    # Destroy canvas mid-render (queued dirty)
    bridge.set_coalescing_enabled(True)
    state.fg_color = "#ff00ff"
    state.schedule_render(canvas)
    canvas.destroy()
    bridge.flush_pending()

    # Unknown mode is a no-op
    c2 = CTkCanvas(ctk_root, width=20, height=20, highlightthickness=0)
    s2 = bridge.get_or_create_state(c2)
    s2.mode = "unknown_mode"
    s2.width = 20
    s2.height = 20
    s2.render_and_blit(c2)
    # Zero dimensions is a no-op
    s2.width = 0
    s2.render_and_blit(c2)
    c2.destroy()


def test_bridge_9slice_transitions_and_shrink_hysteresis(clean_patch, ctk_root):
    canvas = CTkCanvas(ctk_root, width=400, height=300, bg="#000000", highlightthickness=0)
    state = bridge.get_or_create_state(canvas)

    # 1. Sharp rect with border -> sharp resize-only path
    state.mode = "rect"
    state.width, state.height = 100, 50
    state.corner_radius, state.border_width = 0.0, 2.0
    state.fg_color, state.border_color, state.bg_color = "#ff0000", "#00ff00", "#000000"
    state.render_and_blit(canvas)
    assert state.ns_active is True
    assert state.ns_border_rects is not None
    assert state.ns_fill_rects is not None
    state.width, state.height = 120, 60
    state.render_and_blit(canvas)

    # 2. Switch to rounded rect with same topology, then change color (same topology update)
    state.corner_radius = 10.0
    state.render_and_blit(canvas)
    assert state.ns_corners is not None
    state.fg_color = "#0000ff"
    state.border_color = "#ffff00"
    state.render_and_blit(canvas)

    # 3. Switch to semi-transparent fill -> clears 9-slice, uses full surface
    state.fg_color = "#0000ff80"
    state.render_and_blit(canvas)
    assert state.ns_active is False
    assert state.image_item_id is not None

    # 4. Grow full surface to 600x400, then shrink for 8 frames -> triggers shrink hysteresis
    state.width, state.height = 600, 400
    state.render_and_blit(canvas)
    big_cap = state.photo_cap_size
    assert big_cap[0] >= 600

    state.width, state.height = 80, 60
    for _ in range(8):
        state.render_and_blit(canvas)
    assert state.photo_cap_size[0] < big_cap[0]

    # 5. Switch from full surface back to 9-slice -> clears full surface item
    state.fg_color = "#22cc44"
    state.render_and_blit(canvas)
    assert state.ns_active is True
    assert state.image_item_id is None

    # 6. Background corners -> full surface with corner colors
    state.has_bg_corners = True
    state.bg_corner_tl = "#ff0000"
    state.bg_corner_tr = "#00ff00"
    state.bg_corner_br = "#0000ff"
    state.bg_corner_bl = "#ffff00"
    state.render_and_blit(canvas)
    assert state.ns_active is False

    # 7. Missing fg_color early return
    state.has_bg_corners = False
    state.fg_color = None
    state.render_and_blit(canvas)

    # 8. Clear all states with scheduled callback
    state.fg_color = "#112233"
    state.schedule_render(canvas)
    bridge.clear_all_states()
    assert bridge._scheduled_after == {}

    canvas.destroy()


def test_bridge_clear_all_states_tolerates_destroyed_canvas(clean_patch, ctk_root):
    canvas = CTkCanvas(ctk_root, width=40, height=40, highlightthickness=0)
    state = bridge.get_or_create_state(canvas)
    state.mode = "rect"
    state.width = 40
    state.height = 40
    state.fg_color = "#123456"
    state.schedule_render(canvas)
    canvas.destroy()
    bridge.clear_all_states()
    assert bridge._scheduled_after == {}


# =============================================================================
# 3. compat.py — Exhaustive Contract Checker Branches
# =============================================================================
def test_compat_version_parsing_edge_cases():
    assert compat.parse_version_tuple(None) is None
    assert compat.parse_version_tuple("") is None
    assert compat.parse_version_tuple("5") == (5, 0, 0)
    assert compat.parse_version_tuple("5.3") == (5, 3, 0)
    assert compat.is_version_in_tested_range(None) is False
    assert compat.is_version_in_tested_range("abc") is False


def test_compat_check_contract_failure_modes():
    def _reason(cls: type, contract: compat.MethodContract) -> str | None:
        return compat._check_contract(cls, contract)

    c_flex = compat.MethodContract("CTkCanvas", "itemconfig", (), critical=True, flexible_canvas_args=True)
    c_cfg = compat.MethodContract("CTkCanvas", "configure", (), critical=True, flexible_canvas_args=True)
    c_draw = compat.MethodContract(
        "DrawEngine", "draw_rect", ("width", "height"), optional_params=("opt",)
    )

    class MissingAttr:
        pass

    assert "Missing attribute" in (_reason(MissingAttr, c_draw) or "")

    class NotCallable:
        draw_rect = 42

    assert "not callable" in (_reason(NotCallable, c_draw) or "")

    class ZeroParams:
        @staticmethod
        def draw_rect() -> None:
            pass

    assert "no 'self'" in (_reason(ZeroParams, c_draw) or "")

    class NoTagId:
        def itemconfig(self, *, fill: str = "") -> None:
            pass

    assert "does not accept a tag/id" in (_reason(NoTagId, c_flex) or "")

    class NoArgsConfigure:
        def configure(self) -> None:
            pass

    assert "unexpected signature" in (_reason(NoArgsConfigure, c_cfg) or "")

    class TooFewArgs:
        def draw_rect(self, width: int) -> None:
            pass

    assert "expects 1 positional args" in (_reason(TooFewArgs, c_draw) or "")

    class ExtraRequired:
        def draw_rect(self, width: int, height: int, opt: int, extra: int) -> None:
            pass

    assert "unexpected required parameter" in (_reason(ExtraRequired, c_draw) or "")

    class WrongOptional:
        def draw_rect(self, width: int, height: int, wrong_opt: int = 0) -> None:
            pass

    assert "optional parameter mismatch" in (_reason(WrongOptional, c_draw) or "")


# =============================================================================
# 4. patcher.py — All Managed Tags, Non-Finite Fallback, Lifecycle, DPI Scaling
# =============================================================================
def test_patcher_all_helpers_and_policies():
    assert patcher._coerce_options({"bg": "#111111"}, {"fg": "#222222"}) == {
        "bg": "#111111",
        "fg": "#222222",
    }
    assert patcher._coerce_options(None, {"bg": "#333333"}) == {"bg": "#333333"}
    assert patcher._coerce_itemconfig_options(({"fill": "#ff0000"},), {"outline": "#00ff00"}) == {
        "fill": "#ff0000",
        "outline": "#00ff00",
    }
    assert patcher._coerce_itemconfig_options((), {"fill": "#0000ff"}) == {"fill": "#0000ff"}

    class _DummyEngine:
        _round_width_to_even_numbers = True
        _round_height_to_even_numbers = True

    assert patcher._prepare_geometry(_DummyEngine(), 101, 51) == (100, 50)
    with pytest.raises(ValueError, match="Non-finite"):
        patcher._prepare_geometry(_DummyEngine(), float("nan"), 10)
    with pytest.raises(ValueError, match="Non-finite"):
        patcher._prepare_geometry(_DummyEngine(), 10, float("inf"))

    # _emit_policy critical failure raise
    bad_report = compat.CompatibilityReport(
        ctk_version="5.0.0",
        in_tested_range=True,
        critical_ok=False,
        skipped_hooks={"CTkCanvas.itemconfig": "missing"},
    )
    with pytest.raises(ctk_boost.IncompatibleCTkError, match="Critical CustomTkinter hooks"):
        patcher._emit_policy(bad_report, "raise")


def test_patcher_all_managed_tags_and_configure_dict(clean_patch, ctk_root):
    clean_patch.patch()
    canvas = CTkCanvas(ctk_root, width=100, height=60, bg="#101010", highlightthickness=0)
    state = bridge.get_or_create_state(canvas)
    state.mode = "rect"
    state.width = 100
    state.height = 60

    tags = [
        ("inner_parts", "#111111", "fg_color"),
        ("border_parts", "#222222", "border_color"),
        ("progress_parts", "#333333", "progress_color"),
        ("slider_parts", "#444444", "slider_color"),
        ("scrollbar_parts", "#555555", "scrollbar_color"),
        ("inner_parts_left", "#666666", "left_fg_color"),
        ("border_parts_left", "#777777", "left_border_color"),
        ("inner_parts_right", "#888888", "right_fg_color"),
        ("border_parts_right", "#999999", "right_border_color"),
        ("background_corner_top_left", "#aaaaaa", "bg_corner_tl"),
        ("background_corner_top_right", "#bbbbbb", "bg_corner_tr"),
        ("background_corner_bottom_right", "#cccccc", "bg_corner_br"),
        ("background_corner_bottom_left", "#dddddd", "bg_corner_bl"),
    ]
    for tag, color, attr in tags:
        canvas.itemconfig(tag, fill=color)
        assert getattr(state, attr) == color

    canvas.configure({"bg": "#202020"})
    assert state.bg_color == "#202020"
    canvas.config(background="#303030")
    assert state.bg_color == "#303030"

    # Legacy tag clearing when items actually exist
    canvas.create_rectangle(0, 0, 10, 10, tags=("inner_parts",))
    patcher._clear_legacy_tags(canvas, ("inner_parts",), state=state, group_bit=1)
    assert canvas.find_withtag("inner_parts") == ()
    # Second call with bit already set is a fast no-op
    patcher._clear_legacy_tags(canvas, ("inner_parts",), state=state, group_bit=1)

    ctk_root.update_idletasks()
    canvas.destroy()


def test_patcher_non_finite_geometry_falls_back_cleanly(clean_patch, ctk_root):
    clean_patch.patch()
    canvas = CTkCanvas(ctk_root, width=80, height=40, highlightthickness=0)
    engine = DrawEngine(canvas)
    nan = float("nan")

    # Zero/negative/NaN dimensions fall back to original CTk DrawEngine
    assert isinstance(engine.draw_rounded_rect_with_border(0, 10, 4, 1), bool)
    assert isinstance(engine.draw_rounded_progress_bar_with_border(0, 10, 4, 1, 0.0, 0.5, "w"), bool)
    assert isinstance(engine.draw_rounded_slider_with_border_and_button(0, 10, 4, 1, 10, 5, 0.5, "w"), bool)
    assert isinstance(engine.draw_rounded_scrollbar(0, 10, 4, 1, 0.0, 0.5, "vertical"), bool)
    assert isinstance(engine.draw_rounded_rect_with_border_vertical_split(0, 10, 4, 1, 5), bool)

    # NaN corner_radius falls back cleanly without crashing
    assert isinstance(engine.draw_rounded_rect_with_border(40, 20, nan, 1), bool)
    canvas.destroy()


def test_patcher_repeated_patch_unpatch_cycles_no_leaks(clean_patch, ctk_root):
    for _ in range(15):
        clean_patch.patch()
        assert clean_patch.is_patched() is True
        f = ctk.CTkFrame(ctk_root, width=60, height=30, corner_radius=6, border_width=1)
        f.pack()
        ctk_root.update_idletasks()
        f.destroy()
        clean_patch.unpatch()
        assert clean_patch.is_patched() is False
        assert patcher._originals == {}
        assert bridge._scheduled_after == {}
        assert bridge._dirty_by_interp == {}
        assert bridge._corner_photo_cache == {}


@pytest.mark.parametrize("scale", [0.5, 1.0, 1.25, 2.0, 4.0])
def test_patcher_widgets_across_dpi_scales(clean_patch, ctk_root, scale: float):
    clean_patch.patch()
    old_scale = ctk.ScalingTracker.get_widget_scaling(ctk_root)
    try:
        ctk.set_widget_scaling(scale)
        widgets = [
            ctk.CTkFrame(ctk_root, width=80, height=40, corner_radius=8, border_width=2),
            ctk.CTkButton(ctk_root, text="Btn", width=80, height=32, corner_radius=6),
            ctk.CTkEntry(ctk_root, width=80, height=28, corner_radius=6),
            ctk.CTkSlider(ctk_root, width=80, from_=0, to=1),
            ctk.CTkProgressBar(ctk_root, width=80, height=12),
            ctk.CTkScrollableFrame(ctk_root, width=80, height=60),
        ]
        for w in widgets:
            w.pack()
        ctk_root.update_idletasks()
        for w in widgets:
            w.destroy()
    finally:
        ctk.set_widget_scaling(old_scale)


def test_patcher_draw_background_corners_on_destroyed_canvas(clean_patch, ctk_root):
    clean_patch.patch()
    canvas = CTkCanvas(ctk_root, width=40, height=40, highlightthickness=0)
    engine = DrawEngine(canvas)
    canvas.destroy()
    assert engine.draw_background_corners(40, 40) is False
