"""Structure-aware Hypothesis fuzzing (property-based + stateful) for ctk_boost."""

from __future__ import annotations

import gc
import math
import subprocess
import sys

import customtkinter as ctk
import pytest
from hypothesis import HealthCheck, given, settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

import ctk_boost
from ctk_boost import _ctk_boost, bridge


HEX_COLORS = st.sampled_from(
    [
        "#000000",
        "#ffffff",
        "#1f6aa5",
        "#f0a",
        "#f0a8",
        "#11223380",
        "#11223300",
        "transparent",
        "rgb(10, 20, 30)",
        "rgba(255, 0, 128, 0.5)",
    ]
)

BAD_COLORS = st.one_of(
    st.just(""),
    st.just("#"),
    st.just("#zzzzzz"),
    st.just("rgb(999, 0, 0)"),
    st.text(min_size=0, max_size=40),
)


@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
@given(s=st.text(min_size=0, max_size=80))
def test_fuzz_parse_color_never_crashes(s: str) -> None:
    res = _ctk_boost.parse_color(s)
    if res is not None:
        r, g, b, a = res
        assert 0 <= r <= 255
        assert 0 <= g <= 255
        assert 0 <= b <= 255
        assert 0 <= a <= 255


@settings(max_examples=80, suppress_health_check=[HealthCheck.too_slow])
@given(
    w=st.integers(min_value=-5, max_value=240),
    h=st.integers(min_value=-5, max_value=240),
    r=st.floats(allow_nan=True, allow_infinity=True, width=64),
    bw=st.floats(allow_nan=True, allow_infinity=True, width=64),
    scale=st.floats(allow_nan=True, allow_infinity=True, width=64),
    fg=HEX_COLORS,
    bd=HEX_COLORS,
    bg=HEX_COLORS,
    unpremul=st.booleans(),
)
def test_fuzz_renderer_rounded_rect_invariants(
    w: int,
    h: int,
    r: float,
    bw: float,
    scale: float,
    fg: str,
    bd: str,
    bg: str,
    unpremul: bool,
) -> None:
    renderer = _ctk_boost.Renderer()
    if w <= 0 or h <= 0:
        with pytest.raises(ValueError):
            renderer.render_rounded_rect(w, h, r, bw, fg, bd, bg, scale, unpremul)
        return

    ok = renderer.render_rounded_rect(w, h, r, bw, fg, bd, bg, scale, unpremul)
    assert ok is True
    assert 0 < renderer.width <= renderer.cap_width
    assert 0 < renderer.height <= renderer.cap_height
    assert renderer.stride >= renderer.width * 4
    mv = renderer.buffer()
    assert isinstance(mv, memoryview)
    assert len(mv) == renderer.stride * renderer.height


class CTkMonkeyPatchStateMachine(RuleBasedStateMachine):
    """Stateful fuzzer exercising widget creation, configure mutations, resizes, and flush."""

    def __init__(self) -> None:
        super().__init__()
        if not ctk_boost.is_patched():
            ctk_boost.patch(on_incompatible="silent")
        self.root = ctk.CTk()
        self.root.withdraw()
        self.widgets: list[ctk.CTkBaseClass] = []

    @rule(
        kind=st.sampled_from(["frame", "button", "progressbar", "slider"]),
        w=st.integers(min_value=1, max_value=240),
        h=st.integers(min_value=1, max_value=120),
        radius=st.integers(min_value=0, max_value=60),
    )
    def create_widget(self, kind: str, w: int, h: int, radius: int) -> None:
        if len(self.widgets) >= 6:
            return
        if kind == "frame":
            widget = ctk.CTkFrame(self.root, width=w, height=h, corner_radius=radius)
        elif kind == "button":
            widget = ctk.CTkButton(self.root, text="Fuzz", width=w, height=h, corner_radius=radius)
        elif kind == "progressbar":
            widget = ctk.CTkProgressBar(self.root, width=w, height=max(4, min(h, 32)), corner_radius=radius)
        else:
            widget = ctk.CTkSlider(self.root, width=w, height=max(8, min(h, 32)), corner_radius=radius)
        widget.pack()
        self.widgets.append(widget)

    @rule(
        idx=st.integers(min_value=0, max_value=5),
        w=st.integers(min_value=1, max_value=280),
        h=st.integers(min_value=1, max_value=160),
        fg=st.sampled_from(["#1f6aa5", "#228833", "#cc3344", "transparent", "red"]),
    )
    def mutate_widget(self, idx: int, w: int, h: int, fg: str) -> None:
        if not self.widgets:
            return
        widget = self.widgets[idx % len(self.widgets)]
        try:
            widget.configure(width=w, height=h, fg_color=fg)
        except (ValueError, Exception):
            pass

    @rule()
    def flush_ui(self) -> None:
        self.root.update_idletasks()

    @rule(idx=st.integers(min_value=0, max_value=5))
    def destroy_widget(self, idx: int) -> None:
        if not self.widgets:
            return
        widget = self.widgets.pop(idx % len(self.widgets))
        widget.destroy()

    @invariant()
    def patch_remains_active(self) -> None:
        assert ctk_boost.is_patched() is True

    def teardown(self) -> None:
        for w in self.widgets:
            try:
                w.destroy()
            except Exception:
                pass
        self.widgets.clear()
        bridge.flush_pending()
        self.root.destroy()
        if ctk_boost.is_patched():
            ctk_boost.unpatch()


TestCTkMonkeyPatchFuzz = CTkMonkeyPatchStateMachine.TestCase
TestCTkMonkeyPatchFuzz.settings = settings(
    max_examples=25,
    stateful_step_count=15,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)


class LeakDetectionStateMachine(RuleBasedStateMachine):
    """Stateful fuzzer that skips unpatch() and checks for Renderer/cache leaks on teardown."""

    def __init__(self) -> None:
        super().__init__()
        if not ctk_boost.is_patched():
            ctk_boost.patch(on_incompatible="silent")
        self.root: ctk.CTk | None = None
        self.toplevel: ctk.CTkToplevel | None = None
        self.widgets: list[ctk.CTkBaseClass] = []
        self._ensure_root()

    def _ensure_root(self) -> None:
        if self.root is None:
            self.root = ctk.CTk()
            self.root.withdraw()
            self.toplevel = None
            self.widgets = []

    @rule(
        kind=st.sampled_from(["frame", "button", "progressbar", "slider", "scrollbar", "segmented"]),
        w=st.integers(min_value=8, max_value=180),
        h=st.integers(min_value=8, max_value=80),
        radius=st.integers(min_value=0, max_value=24),
        use_toplevel=st.booleans(),
    )
    def create_widget(self, kind: str, w: int, h: int, radius: int, use_toplevel: bool) -> None:
        self._ensure_root()
        assert self.root is not None
        if len(self.widgets) >= 8:
            return
        parent: ctk.CTk | ctk.CTkToplevel = self.root
        if use_toplevel:
            if self.toplevel is None:
                self.toplevel = ctk.CTkToplevel(self.root)
                self.toplevel.withdraw()
            parent = self.toplevel
        if kind == "frame":
            widget: ctk.CTkBaseClass = ctk.CTkFrame(parent, width=w, height=h, corner_radius=radius)
        elif kind == "button":
            widget = ctk.CTkButton(parent, text="L", width=w, height=h, corner_radius=radius)
        elif kind == "progressbar":
            widget = ctk.CTkProgressBar(parent, width=w, height=max(4, min(h, 24)), corner_radius=radius)
        elif kind == "slider":
            widget = ctk.CTkSlider(parent, width=w, height=max(8, min(h, 24)), corner_radius=radius)
        elif kind == "scrollbar":
            widget = ctk.CTkScrollbar(parent, width=max(8, min(w, 24)), height=h)
        else:
            widget = ctk.CTkSegmentedButton(parent, values=["A", "B"], corner_radius=radius)
        widget.pack()
        self.widgets.append(widget)

    @rule(
        idx=st.integers(min_value=0, max_value=7),
        w=st.integers(min_value=8, max_value=200),
        h=st.integers(min_value=8, max_value=100),
        fg=st.sampled_from(["#1f6aa5", "#228833", "#cc3344", "transparent"]),
    )
    def mutate_widget(self, idx: int, w: int, h: int, fg: str) -> None:
        if not self.widgets:
            return
        widget = self.widgets[idx % len(self.widgets)]
        try:
            widget.configure(width=w, height=h, fg_color=fg)
        except Exception:
            pass

    @rule()
    def maybe_flush(self) -> None:
        if self.root is not None:
            self.root.update_idletasks()

    @rule(idx=st.integers(min_value=0, max_value=7))
    def destroy_widget(self, idx: int) -> None:
        if not self.widgets:
            return
        widget = self.widgets.pop(idx % len(self.widgets))
        widget.destroy()

    @rule()
    def cycle_root(self) -> None:
        self._destroy_root_and_assert_clean()
        self._ensure_root()

    def _destroy_root_and_assert_clean(self) -> None:
        self.widgets.clear()
        self.toplevel = None
        if self.root is not None:
            self.root.destroy()
            self.root = None
        gc.collect()
        assert len(bridge._canvas_states) == 0
        assert len(bridge._corner_renderers) == 0
        assert len(bridge._corner_photo_cache) == 0
        assert len(bridge._dirty_by_interp) == 0
        assert len(bridge._scheduled_after) == 0
        assert len(bridge._interp_tokens) == 0
        assert len(bridge._interp_finalizers) == 0
        live_renderers = sum(1 for obj in gc.get_objects() if isinstance(obj, _ctk_boost.Renderer))
        assert live_renderers == 0, f"Leaked {live_renderers} Renderer instances after root.destroy()"

    def teardown(self) -> None:
        self._destroy_root_and_assert_clean()


TestLeakDetectionFuzz = LeakDetectionStateMachine.TestCase
TestLeakDetectionFuzz.settings = settings(
    max_examples=20,
    stateful_step_count=15,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)


@settings(max_examples=5, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    n_widgets=st.integers(min_value=1, max_value=25),
    do_flush=st.booleans(),
    do_destroy=st.booleans(),
    corner_radius=st.integers(min_value=0, max_value=16),
)
def test_fuzz_subprocess_no_nanobind_leaks(
    n_widgets: int,
    do_flush: bool,
    do_destroy: bool,
    corner_radius: int,
) -> None:
    code = f"""
import customtkinter as ctk, ctk_boost
ctk_boost.patch(on_incompatible="silent")
root = ctk.CTk()
root.withdraw()
for _ in range({n_widgets}):
    ctk.CTkFrame(root, width=40, height=40, corner_radius={corner_radius}).pack()
    ctk.CTkButton(root, text="x", corner_radius={corner_radius}).pack()
if {do_flush!r}:
    root.update_idletasks()
if {do_destroy!r}:
    root.destroy()
"""
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "nanobind: leaked" not in proc.stderr, proc.stderr
    assert "nanobind: leaked" not in proc.stdout, proc.stdout
