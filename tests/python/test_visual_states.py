"""Visual audit tests for edge geometries, scaling, modes, and dynamic states.

Covers geometry clamping, high-DPI scaling, Light vs Dark mode across key
widgets, background-corner masking, dynamic transitions after draw, synthetic
Tk event-driven states, and unpatch restoration.

Run with:
    xvfb-run -a -s "-screen 0 1280x1024x24" pytest tests/python/test_visual_states.py -v
"""

from __future__ import annotations

import sys
import tkinter as tk

import customtkinter as ctk
import pytest

from visual_audit_helpers import (
    assert_images_match,
    capture_pair,
    capture_widget_image,
    create_root,
    pump_ui,
    reset_ctk_globals,  # noqa: F401
)

import ctk_boost


# ---------------------------------------------------------------------------
# 1. Edge cases & geometry clamping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "w,h,radius,border",
    [
        (300, 20, 10, 2),   # wide thin strip
        (20, 300, 10, 2),   # tall thin strip
        (1, 1, 0, 0),       # 1x1 tiny widget
        (4, 4, 2, 0),       # 4x4 tiny rounded widget
        (80, 40, 100, 2),   # radius > min(w, h) / 2 (must clamp)
        (80, 40, 100, 0),   # radius > min(w, h) / 2, no border
    ],
)
def test_edge_geometries(request, w: int, h: int, radius: int, border: int):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(
            root,
            width=w,
            height=h,
            corner_radius=radius,
            border_width=border,
            fg_color="#2d8a4e",
            border_color="#f59e0b",
            bg_color=bg,
        )
        frame.pack(padx=12, pady=12)
        return frame

    unpatched, patched = capture_pair(build, root_bg=bg)
    samples = [("center", w // 2, h // 2)] if w >= 4 and h >= 4 else []
    if w * h <= 64:
        mae_limit, outlier_limit = (6.0, 0.30) if sys.platform == "win32" else (5.0, 0.15)
    elif radius > min(w, h) / 2:
        mae_limit, outlier_limit = 3.5, 0.10
    else:
        mae_limit, outlier_limit = 2.5, 0.02
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        mae_threshold=mae_limit,
        max_outlier_ratio=outlier_limit,
        sample_points=samples,
    )


# ---------------------------------------------------------------------------
# 2. High-DPI scaling
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scaling", [1.5, 2.0])
def test_high_dpi_scaling(request, scaling: float):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(
            root,
            width=140,
            height=70,
            corner_radius=12,
            border_width=2,
            fg_color="#1f6aa5",
            border_color="#ffffff",
            bg_color=bg,
        )
        frame.pack(padx=12, pady=12)
        return frame

    unpatched, patched = capture_pair(build, widget_scaling=scaling, root_bg=bg)
    w, h = unpatched.size
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        sample_points=[("center", w // 2, h // 2), ("bg_tl", 0, 0), ("bg_br", w - 1, h - 1)],
    )


# ---------------------------------------------------------------------------
# 3. Light vs Dark mode across key widgets
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode,bg", [("Light", "#ebebeb"), ("Dark", "#242424")])
def test_appearance_modes_frame(request, mode: str, bg: str):
    def build(root: ctk.CTk) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(
            root,
            width=160,
            height=80,
            corner_radius=14,
            border_width=2,
            bg_color="transparent",
        )
        frame.pack(padx=12, pady=12)
        return frame

    unpatched, patched = capture_pair(build, appearance_mode=mode, root_bg=bg)
    w, h = unpatched.size
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        sample_points=[("center", w // 2, h // 2), ("bg_tl", 0, 0)],
    )


@pytest.mark.parametrize("mode,bg", [("Light", "#ebebeb"), ("Dark", "#242424")])
@pytest.mark.parametrize("widget_kind", ["button", "entry", "combobox", "switch", "tabview"])
def test_appearance_modes_key_widgets(request, mode: str, bg: str, widget_kind: str):
    def build(root: ctk.CTk) -> tk.Misc:
        if widget_kind == "button":
            w = ctk.CTkButton(root, width=160, height=36, corner_radius=8, text="Action")
        elif widget_kind == "entry":
            w = ctk.CTkEntry(root, width=180, height=34, corner_radius=8, border_width=2)
            w.insert(0, f"{mode} mode")
        elif widget_kind == "combobox":
            w = ctk.CTkComboBox(root, values=["One", "Two", "Three"], width=180, height=34, corner_radius=8)
            w.set("One")
        elif widget_kind == "switch":
            w = ctk.CTkSwitch(root, text=f"{mode} Switch")
            w.select()
        else:
            w = ctk.CTkTabview(root, width=320, height=120)
            w.add("First")
            w.add("Second")
            w.set("First")
        w.pack(padx=12, pady=12)
        return w

    unpatched, patched = capture_pair(build, appearance_mode=mode, root_bg=bg)
    if widget_kind == "tabview":
        w, h = unpatched.size
        strip_h = min(h, 52)
        unpatched = unpatched.crop((0, 0, w, strip_h))
        patched = patched.crop((0, 0, w, strip_h))
    outlier_limit = 0.04 if widget_kind == "switch" else 0.02
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        max_outlier_ratio=outlier_limit,
        sample_points=[("bg_tl", 0, 0)],
    )


# ---------------------------------------------------------------------------
# 4. Background-corner masking on contrasting parent backgrounds
# ---------------------------------------------------------------------------


def test_background_corner_masking_contrasting_parent(request):
    root_bg = "#1e293b"

    def build(root: ctk.CTk) -> ctk.CTkFrame:
        outer = ctk.CTkFrame(
            root,
            width=260,
            height=120,
            corner_radius=18,
            border_width=2,
            fg_color="#dc2626",
            border_color="#fef08a",
            bg_color=root_bg,
        )
        outer.pack(padx=12, pady=12)
        outer.pack_propagate(False)
        btn = ctk.CTkButton(
            outer,
            width=160,
            height=44,
            corner_radius=20,
            border_width=2,
            fg_color="#0f172a",
            border_color="#38bdf8",
            text="Masked Corners",
            bg_color="#dc2626",
        )
        btn.pack(expand=True)
        return outer

    unpatched, patched = capture_pair(build, root_bg=root_bg)
    w, h = unpatched.size
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        max_outlier_ratio=0.04,
        sample_points=[("bg_tl", 0, 0), ("bg_tr", w - 1, 0), ("bg_bl", 0, h - 1), ("bg_br", w - 1, h - 1)],
    )


# ---------------------------------------------------------------------------
# 5. Dynamic state transitions after initial draw
# ---------------------------------------------------------------------------


def test_dynamic_configure_after_draw(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(
            root,
            width=160,
            height=80,
            corner_radius=6,
            border_width=1,
            fg_color="#1f6aa5",
            border_color="#444444",
            bg_color=bg,
        )
        frame.pack(padx=12, pady=12)
        return frame

    def mutate(root: ctk.CTk, widget: tk.Misc) -> None:
        widget.configure(
            fg_color="#c2410c",
            border_color="#fde047",
            corner_radius=20,
            border_width=4,
        )

    unpatched, patched = capture_pair(build, root_bg=bg, after_build=mutate)
    w, h = unpatched.size
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        max_outlier_ratio=0.04,
        sample_points=[("center", w // 2, h // 2), ("border_top_mid", w // 2, 2), ("bg_tl", 0, 0)],
    )


def test_dynamic_appearance_mode_switch(request):
    def build(root: ctk.CTk) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(root, width=220, height=110, corner_radius=12, border_width=2)
        frame.pack(padx=12, pady=12)
        frame.pack_propagate(False)
        btn = ctk.CTkButton(frame, text="Adaptive", width=120, height=34, corner_radius=8)
        btn.pack(expand=True)
        return frame

    def switch_to_light(root: ctk.CTk, widget: tk.Misc) -> None:
        ctk.set_appearance_mode("Light")
        pump_ui(root, rounds=3)

    unpatched, patched = capture_pair(build, appearance_mode="Dark", after_build=switch_to_light)
    assert_images_match(unpatched, patched, request.node.name, max_outlier_ratio=0.03)


def test_dynamic_resize_after_draw(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(
            root,
            width=120,
            height=60,
            corner_radius=10,
            border_width=2,
            fg_color="#1f6aa5",
            border_color="#e2e8f0",
            bg_color=bg,
        )
        frame.pack(padx=12, pady=12)
        return frame

    def resize(root: ctk.CTk, widget: tk.Misc) -> None:
        widget.configure(width=240, height=110)
        pump_ui(root, rounds=3)

    unpatched, patched = capture_pair(build, root_bg=bg, after_build=resize)
    w, h = unpatched.size
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        sample_points=[("center", w // 2, h // 2), ("bg_tl", 0, 0), ("bg_br", w - 1, h - 1)],
    )


def test_dynamic_tab_switch(request):
    bg = "#242424"

    def build(root: ctk.CTk) -> ctk.CTkTabview:
        tv = ctk.CTkTabview(root, width=380, height=140, bg_color=bg)
        tv.add("Home")
        tv.add("Details")
        tv.add("Logs")
        tv.set("Home")
        tv.pack(padx=12, pady=12)
        return tv

    def switch_tab(root: ctk.CTk, widget: tk.Misc) -> None:
        assert isinstance(widget, ctk.CTkTabview)
        widget.set("Logs")
        pump_ui(root, rounds=3)

    unpatched, patched = capture_pair(build, root_bg=bg, after_build=switch_tab)
    w, h = unpatched.size
    strip_h = min(h, 52)
    assert_images_match(
        unpatched.crop((0, 0, w, strip_h)),
        patched.crop((0, 0, w, strip_h)),
        request.node.name,
        sample_points=[("bg_tl", 0, 0)],
    )


def test_dynamic_controls_toggle(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkFrame:
        panel = ctk.CTkFrame(root, width=260, height=180, corner_radius=12, border_width=1, bg_color=bg)
        panel.pack(padx=12, pady=12)
        panel.pack_propagate(False)
        cb = ctk.CTkCheckBox(panel, text="Check")
        cb.pack(pady=6)
        sw = ctk.CTkSwitch(panel, text="Toggle")
        sw.pack(pady=6)
        sl = ctk.CTkSlider(panel, width=200, from_=0.0, to=1.0)
        sl.set(0.1)
        sl.pack(pady=6)
        pb = ctk.CTkProgressBar(panel, width=200)
        pb.set(0.1)
        pb.pack(pady=6)
        panel._refs = (cb, sw, sl, pb)  # type: ignore[attr-defined]
        return panel

    def toggle_all(root: ctk.CTk, widget: tk.Misc) -> None:
        cb, sw, sl, pb = widget._refs  # type: ignore[attr-defined]
        cb.select()
        sw.select()
        sl.set(0.85)
        pb.set(0.75)
        pump_ui(root, rounds=3)

    unpatched, patched = capture_pair(build, root_bg=bg, after_build=toggle_all)
    assert_images_match(unpatched, patched, request.node.name, max_outlier_ratio=0.04)


# ---------------------------------------------------------------------------
# 6. Synthetic Tk event-driven hover & focus states
# ---------------------------------------------------------------------------


def test_button_synthetic_hover_event(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkButton:
        btn = ctk.CTkButton(
            root,
            width=160,
            height=40,
            corner_radius=10,
            border_width=2,
            fg_color="#1f6aa5",
            hover_color="#144870",
            border_color="#e2e8f0",
            text="Hover Me",
            bg_color=bg,
        )
        btn.pack(padx=12, pady=12)
        return btn

    def trigger_hover(root: ctk.CTk, widget: tk.Misc) -> None:
        assert isinstance(widget, ctk.CTkButton)
        widget._canvas.event_generate("<Enter>", x=80, y=20)
        pump_ui(root, rounds=3)

    unpatched, patched = capture_pair(build, root_bg=bg, after_build=trigger_hover)
    # High-contrast rounded border corners add slightly over 2% AA delta on this button size.
    assert_images_match(
        unpatched,
        patched,
        request.node.name,
        max_outlier_ratio=0.03,
        sample_points=[("bg_tl", 0, 0)],
    )


def test_entry_synthetic_focus_event(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkEntry:
        entry = ctk.CTkEntry(
            root,
            width=200,
            height=36,
            corner_radius=8,
            border_width=2,
            bg_color=bg,
        )
        entry.insert(0, "Focused")
        entry.pack(padx=12, pady=12)
        return entry

    def trigger_focus(root: ctk.CTk, widget: tk.Misc) -> None:
        assert isinstance(widget, ctk.CTkEntry)
        widget._entry.focus_force()
        widget._entry.event_generate("<FocusIn>")
        pump_ui(root, rounds=3)

    unpatched, patched = capture_pair(build, root_bg=bg, after_build=trigger_focus)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


# ---------------------------------------------------------------------------
# 7. Unpatch restoration
# ---------------------------------------------------------------------------


def test_unpatch_restores_original_rendering(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(
            root,
            width=160,
            height=80,
            corner_radius=12,
            border_width=3,
            fg_color="#1f6aa5",
            border_color="#e2e8f0",
            bg_color=bg,
        )
        frame.pack(padx=12, pady=12)
        return frame

    root1 = create_root(bg_color=bg)
    try:
        baseline = capture_widget_image(root1, build(root1))
    finally:
        root1.destroy()

    ctk_boost.patch()
    assert ctk_boost.is_patched()
    ctk_boost.unpatch()
    assert not ctk_boost.is_patched()

    root2 = create_root(bg_color=bg)
    try:
        restored = capture_widget_image(root2, build(root2))
    finally:
        root2.destroy()

    assert_images_match(
        baseline,
        restored,
        request.node.name,
        mae_threshold=0.0,
        max_outlier_ratio=0.0,
        aa_tolerance=0,
    )
