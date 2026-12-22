"""Structure-aware Hypothesis fuzzing (property-based + stateful) for ctk_boost."""

from __future__ import annotations

import math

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
