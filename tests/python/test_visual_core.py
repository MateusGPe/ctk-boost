"""Visual audit tests for core CustomTkinter widgets.

Covers CTkFrame, CTkButton, CTkLabel, CTkEntry, CTkCheckBox, CTkRadioButton,
CTkSwitch, CTkSlider, CTkProgressBar, and CTkScrollbar across shapes, states,
and orientations.

Run with:
    xvfb-run -a -s "-screen 0 1280x1024x24" pytest tests/python/test_visual_core.py -v
"""

from __future__ import annotations

import sys
from typing import Any

import customtkinter as ctk
import pytest

from visual_audit_helpers import (
    assert_images_match,
    capture_pair,
    reset_ctk_globals,  # noqa: F401
)


# ---------------------------------------------------------------------------
# 1. CTkFrame: corner_radius x border_width matrix + nested frames
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("corner_radius", [0, 8, 25])
@pytest.mark.parametrize("border_width", [0, 2, 5])
def test_ctk_frame_radius_and_border(request, corner_radius: int, border_width: int):
    w, h = 160, 80
    fg = "#1f6aa5"
    border = "#f0f0f0"
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(
            root,
            width=w,
            height=h,
            corner_radius=corner_radius,
            border_width=border_width,
            fg_color=fg,
            border_color=border,
            bg_color=bg,
        )
        frame.pack(padx=12, pady=12)
        return frame

    unpatched, patched = capture_pair(build, root_bg=bg)

    samples: list[tuple[str, int, int]] = [("center", w // 2, h // 2)]
    if border_width >= 2:
        samples.append(("border_top_mid", w // 2, max(0, border_width // 2)))
    if corner_radius >= 8:
        samples.extend([
            ("bg_tl", 0, 0),
            ("bg_tr", w - 1, 0),
            ("bg_bl", 0, h - 1),
            ("bg_br", w - 1, h - 1),
        ])

    outlier_limit = 0.04 if corner_radius >= 25 else 0.02
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        max_outlier_ratio=outlier_limit,
        sample_points=samples,
    )


def test_ctk_frame_nested(request):
    bg = "#181818"

    def build(root: ctk.CTk) -> ctk.CTkFrame:
        outer = ctk.CTkFrame(
            root,
            width=220,
            height=140,
            corner_radius=16,
            border_width=2,
            fg_color="#2a2d34",
            border_color="#4a5568",
            bg_color=bg,
        )
        outer.pack(padx=12, pady=12)
        outer.pack_propagate(False)
        inner = ctk.CTkFrame(
            outer,
            width=160,
            height=80,
            corner_radius=12,
            border_width=2,
            fg_color="#1f6aa5",
            border_color="#e2e8f0",
        )
        inner.pack(expand=True)
        return outer

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        sample_points=[("bg_tl", 0, 0), ("inner_center", 110, 70)],
    )


# ---------------------------------------------------------------------------
# 2. CTkButton: variants & states
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case,kwargs",
    [
        ("normal", {"width": 160, "height": 40, "corner_radius": 8, "border_width": 0, "text": "Submit"}),
        (
            "pill",
            {"width": 160, "height": 40, "corner_radius": 20, "border_width": 0, "text": "Pill Button"},
        ),
        (
            "bordered",
            {
                "width": 160,
                "height": 40,
                "corner_radius": 10,
                "border_width": 3,
                "fg_color": "#1f6aa5",
                "border_color": "#ffffff",
                "text": "Bordered",
            },
        ),
        (
            "hover_color",
            {
                "width": 160,
                "height": 40,
                "corner_radius": 10,
                "border_width": 2,
                "fg_color": "#144870",
                "border_color": "#80c0ff",
                "text": "Hovered",
            },
        ),
        (
            "pressed_disabled",
            {
                "width": 160,
                "height": 40,
                "corner_radius": 8,
                "border_width": 1,
                "fg_color": "#3b3b3b",
                "border_color": "#666666",
                "text": "Disabled",
                "state": "disabled",
            },
        ),
        (
            "transparent_fg",
            {
                "width": 160,
                "height": 40,
                "corner_radius": 8,
                "border_width": 2,
                "fg_color": "transparent",
                "border_color": "#3b82f6",
                "text": "Ghost",
            },
        ),
    ],
)
def test_ctk_button_variants(request, case: str, kwargs: dict[str, Any]):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkButton:
        btn = ctk.CTkButton(root, bg_color=bg, **kwargs)
        btn.pack(padx=12, pady=12)
        return btn

    unpatched, patched = capture_pair(build, root_bg=bg)
    w, h = unpatched.size
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        sample_points=[("bg_tl", 0, 0), ("bg_br", w - 1, h - 1)],
    )


# ---------------------------------------------------------------------------
# 3. CTkLabel: rounded fg_color & default
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case,kwargs",
    [
        ("default", {"width": 160, "height": 36, "text": "Plain Label"}),
        (
            "rounded_badge",
            {
                "width": 160,
                "height": 36,
                "corner_radius": 12,
                "fg_color": "#1f6aa5",
                "text_color": "#ffffff",
                "text": "Rounded Badge",
            },
        ),
        (
            "pill_label",
            {
                "width": 120,
                "height": 28,
                "corner_radius": 14,
                "fg_color": "#15803d",
                "text_color": "#f0fdf4",
                "text": "Active",
            },
        ),
    ],
)
def test_ctk_label_variants(request, case: str, kwargs: dict[str, Any]):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkLabel:
        lbl = ctk.CTkLabel(root, bg_color=bg, **kwargs)
        lbl.pack(padx=12, pady=12)
        return lbl

    unpatched, patched = capture_pair(build, root_bg=bg)
    outlier_limit = 0.035 if sys.platform == "win32" and case == "pill_label" else 0.02
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        max_outlier_ratio=outlier_limit,
        sample_points=[("bg_tl", 0, 0)],
    )


# ---------------------------------------------------------------------------
# 4. CTkEntry: text, placeholder, masked, disabled, readonly
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case,kwargs,text",
    [
        ("with_text", {"width": 200, "height": 36, "corner_radius": 8, "border_width": 2}, "Hello ctk-boost"),
        (
            "placeholder",
            {"width": 200, "height": 36, "corner_radius": 8, "border_width": 2, "placeholder_text": "Search..."},
            None,
        ),
        (
            "password_masked",
            {"width": 200, "height": 36, "corner_radius": 8, "border_width": 2, "show": "*"},
            "secret123",
        ),
        (
            "disabled",
            {"width": 200, "height": 36, "corner_radius": 8, "border_width": 2},
            "Disabled entry",
        ),
        (
            "readonly",
            {"width": 200, "height": 36, "corner_radius": 8, "border_width": 2},
            "Readonly entry",
        ),
    ],
)
def test_ctk_entry_states(request, case: str, kwargs: dict[str, Any], text: str | None):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkEntry:
        entry = ctk.CTkEntry(root, bg_color=bg, **kwargs)
        if text is not None:
            entry.insert(0, text)
        if case in ("disabled", "readonly"):
            entry.configure(state=case)
        entry.pack(padx=12, pady=12)
        return entry

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


# ---------------------------------------------------------------------------
# 5. CTkCheckBox, CTkRadioButton, CTkSwitch
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("state,selected", [("normal", True), ("normal", False), ("disabled", True), ("disabled", False)])
def test_ctk_checkbox_states(request, state: str, selected: bool):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkCheckBox:
        cb = ctk.CTkCheckBox(root, text="Enable Blend2D", state=state, bg_color=bg)
        if selected:
            cb.select()
        else:
            cb.deselect()
        cb.pack(padx=12, pady=12)
        return cb

    unpatched, patched = capture_pair(build, root_bg=bg)
    # Unchecked box corners show higher Tk-vs-Blend2D AA contrast on a small canvas.
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        max_outlier_ratio=0.03,
        sample_points=[("bg_tl", 0, 0)],
    )


@pytest.mark.parametrize("state,selected", [("normal", True), ("normal", False), ("disabled", True), ("disabled", False)])
def test_ctk_radiobutton_states(request, state: str, selected: bool):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkRadioButton:
        rb = ctk.CTkRadioButton(root, text="Option A", value=1, state=state, bg_color=bg)
        if selected:
            rb.select()
        else:
            rb.deselect()
        rb.pack(padx=12, pady=12)
        return rb

    unpatched, patched = capture_pair(build, root_bg=bg)
    # Small circular indicator ring is dominated by Tk-vs-Blend2D AA circumference pixels.
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        max_outlier_ratio=0.065,
        sample_points=[("bg_tl", 0, 0)],
    )


@pytest.mark.parametrize("state,selected", [("normal", True), ("normal", False), ("disabled", True), ("disabled", False)])
def test_ctk_switch_states(request, state: str, selected: bool):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkSwitch:
        sw = ctk.CTkSwitch(root, text="Dark Theme", state=state, bg_color=bg)
        if selected:
            sw.select()
        else:
            sw.deselect()
        sw.pack(padx=12, pady=12)
        return sw

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        max_outlier_ratio=0.04,
        sample_points=[("bg_tl", 0, 0)],
    )


# ---------------------------------------------------------------------------
# 6. CTkSlider, CTkProgressBar, CTkScrollbar (orientations & states)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("slider_val", [0.0, 0.5, 1.0])
def test_ctk_slider_horizontal(request, slider_val: float):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkSlider:
        sl = ctk.CTkSlider(root, width=200, height=20, from_=0.0, to=1.0, bg_color=bg)
        sl.set(slider_val)
        sl.pack(padx=12, pady=12)
        return sl

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


@pytest.mark.parametrize("slider_val", [0.0, 0.5, 1.0])
def test_ctk_slider_vertical(request, slider_val: float):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkSlider:
        sl = ctk.CTkSlider(root, width=20, height=180, orientation="vertical", from_=0.0, to=1.0, bg_color=bg)
        sl.set(slider_val)
        sl.pack(padx=12, pady=12)
        return sl

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


def test_ctk_slider_disabled(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkSlider:
        sl = ctk.CTkSlider(root, width=200, height=20, from_=0.0, to=1.0, state="disabled", bg_color=bg)
        sl.set(0.4)
        sl.pack(padx=12, pady=12)
        return sl

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


@pytest.mark.parametrize("value", [0.0, 0.5, 1.0])
def test_ctk_progress_bar_horizontal(request, value: float):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkProgressBar:
        pb = ctk.CTkProgressBar(root, width=200, height=14, corner_radius=7, border_width=1, bg_color=bg)
        pb.set(value)
        pb.pack(padx=12, pady=12)
        return pb

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        max_outlier_ratio=0.04,
        sample_points=[("bg_tl", 0, 0)],
    )


@pytest.mark.parametrize("value", [0.0, 0.5, 1.0])
def test_ctk_progress_bar_vertical(request, value: float):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkProgressBar:
        pb = ctk.CTkProgressBar(
            root,
            width=14,
            height=180,
            corner_radius=7,
            border_width=1,
            orientation="vertical",
            bg_color=bg,
        )
        pb.set(value)
        pb.pack(padx=12, pady=12)
        return pb

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        max_outlier_ratio=0.04,
        sample_points=[("bg_tl", 0, 0)],
    )


def test_ctk_progress_bar_indeterminate(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkProgressBar:
        pb = ctk.CTkProgressBar(
            root,
            width=200,
            height=14,
            corner_radius=7,
            border_width=1,
            mode="indeterminate",
            bg_color=bg,
        )
        pb.set(0.35)
        pb.pack(padx=12, pady=12)
        return pb

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        max_outlier_ratio=0.04,
        sample_points=[("bg_tl", 0, 0)],
    )


def test_ctk_scrollbar_vertical(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkScrollbar:
        sb = ctk.CTkScrollbar(root, height=140, width=16, bg_color=bg)
        sb.set(0.2, 0.7)
        sb.pack(padx=12, pady=12)
        return sb

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


def test_ctk_scrollbar_horizontal(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkScrollbar:
        sb = ctk.CTkScrollbar(root, height=16, width=160, orientation="horizontal", bg_color=bg)
        sb.set(0.15, 0.65)
        sb.pack(padx=12, pady=12)
        return sb

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])
