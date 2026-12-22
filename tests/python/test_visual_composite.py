"""Visual audit tests for composite CustomTkinter widgets and windows.

Covers CTkSegmentedButton, CTkTabview, CTkComboBox, CTkOptionMenu, CTkTextbox,
CTkScrollableFrame, CTkToplevel, and CTkInputDialog.

Run with:
    xvfb-run -a -s "-screen 0 1280x1024x24" pytest tests/python/test_visual_composite.py -v
"""

from __future__ import annotations

import sys
import time
import tkinter as tk

import customtkinter as ctk
import pytest
from PIL import Image, ImageGrab

from visual_audit_helpers import (
    assert_images_match,
    capture_pair,
    capture_widget_image,
    pump_ui,
    reset_ctk_globals,  # noqa: F401
)


# ---------------------------------------------------------------------------
# 1. CTkSegmentedButton: 2 items, 3+ items (first/middle/last), disabled
# ---------------------------------------------------------------------------


def test_ctk_segmented_button_two_items(request):
    bg = "#2b2b2b"

    def build(root: ctk.CTk) -> ctk.CTkSegmentedButton:
        seg = ctk.CTkSegmentedButton(root, values=["Dark", "Light"], corner_radius=8, bg_color=bg)
        seg.set("Dark")
        seg.pack(padx=12, pady=12)
        return seg

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


@pytest.mark.parametrize("selected", ["Overview", "Metrics", "Settings"])
def test_ctk_segmented_button_three_items(request, selected: str):
    bg = "#2b2b2b"

    def build(root: ctk.CTk) -> ctk.CTkSegmentedButton:
        seg = ctk.CTkSegmentedButton(
            root,
            values=["Overview", "Metrics", "Settings"],
            corner_radius=8,
            bg_color=bg,
        )
        seg.set(selected)
        seg.pack(padx=12, pady=12)
        return seg

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


def test_ctk_segmented_button_disabled(request):
    bg = "#2b2b2b"

    def build(root: ctk.CTk) -> ctk.CTkSegmentedButton:
        seg = ctk.CTkSegmentedButton(
            root,
            values=["Alpha", "Beta", "Gamma"],
            corner_radius=8,
            state="disabled",
            bg_color=bg,
        )
        seg.set("Beta")
        seg.pack(padx=12, pady=12)
        return seg

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


# ---------------------------------------------------------------------------
# 2. CTkTabview
# ---------------------------------------------------------------------------


def test_ctk_tabview(request):
    bg = "#242424"

    def build(root: ctk.CTk) -> ctk.CTkTabview:
        tv = ctk.CTkTabview(root, width=520, height=200, bg_color=bg)
        tv.add("Overview")
        tv.add("Data Table (30×6)")
        tv.add("Scrollable Feed (60)")
        tv.add("Controls & Form")
        tv.set("Controls & Form")
        tv.pack(padx=12, pady=12)
        return tv

    unpatched, patched = capture_pair(build, root_bg=bg)
    w, h = unpatched.size
    strip_h = min(h, 52)
    assert_images_match(
        unpatched.crop((0, 0, w, strip_h)),
        patched.crop((0, 0, w, strip_h)),
        request.node.name,
        sample_points=[("bg_tl", 0, 0)],
    )


# ---------------------------------------------------------------------------
# 3. CTkComboBox (vertical-split DrawEngine path) + open dropdown
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("state", ["normal", "readonly", "disabled"])
def test_ctk_combobox_states(request, state: str):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkComboBox:
        cb = ctk.CTkComboBox(
            root,
            values=["Blend2D", "Cairo", "Skia", "Tk Legacy"],
            width=200,
            height=34,
            corner_radius=8,
            border_width=2,
            state=state,
            bg_color=bg,
        )
        cb.set("Blend2D")
        cb.pack(padx=12, pady=12)
        return cb

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="tk.Menu.post() enters a blocking native Win32 modal menu loop",
)
def test_ctk_combobox_open_dropdown(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkComboBox:
        root.geometry("260x200+200+200")
        cb = ctk.CTkComboBox(
            root,
            values=["Blend2D", "Cairo", "Skia"],
            width=200,
            height=34,
            corner_radius=8,
            border_width=2,
            bg_color=bg,
        )
        cb.set("Blend2D")
        cb.pack(padx=12, pady=12)
        return cb

    def open_menu(root: ctk.CTk, widget: tk.Misc) -> None:
        assert isinstance(widget, ctk.CTkComboBox)
        widget._open_dropdown_menu()
        pump_ui(root, rounds=3)

    def grab_with_dropdown(root: ctk.CTk, widget: tk.Misc) -> Image.Image:
        assert isinstance(widget, ctk.CTkComboBox)
        pump_ui(root, rounds=2)
        x = widget.winfo_rootx()
        y = widget.winfo_rooty()
        w = max(1, widget.winfo_width())
        h = max(1, widget.winfo_height())
        return ImageGrab.grab(bbox=(x, y, x + w, y + h + 110)).convert("RGB")

    unpatched, patched = capture_pair(
        build,
        root_bg=bg,
        after_build=open_menu,
        capture_fn=grab_with_dropdown,
    )
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


# ---------------------------------------------------------------------------
# 4. CTkOptionMenu (vertical-split DrawEngine path) + open dropdown
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("state", ["normal", "disabled"])
def test_ctk_optionmenu_states(request, state: str):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkOptionMenu:
        om = ctk.CTkOptionMenu(
            root,
            values=["Fast", "Balanced", "Quality"],
            width=200,
            height=34,
            corner_radius=8,
            state=state,
            bg_color=bg,
        )
        om.set("Balanced")
        om.pack(padx=12, pady=12)
        return om

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="tk.Menu.post() enters a blocking native Win32 modal menu loop",
)
def test_ctk_optionmenu_open_dropdown(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkOptionMenu:
        root.geometry("260x200+200+200")
        om = ctk.CTkOptionMenu(
            root,
            values=["Fast", "Balanced", "Quality"],
            width=200,
            height=34,
            corner_radius=8,
            bg_color=bg,
        )
        om.set("Balanced")
        om.pack(padx=12, pady=12)
        return om

    def open_menu(root: ctk.CTk, widget: tk.Misc) -> None:
        assert isinstance(widget, ctk.CTkOptionMenu)
        widget._open_dropdown_menu()
        pump_ui(root, rounds=3)

    def grab_with_dropdown(root: ctk.CTk, widget: tk.Misc) -> Image.Image:
        assert isinstance(widget, ctk.CTkOptionMenu)
        pump_ui(root, rounds=2)
        x = widget.winfo_rootx()
        y = widget.winfo_rooty()
        w = max(1, widget.winfo_width())
        h = max(1, widget.winfo_height())
        return ImageGrab.grab(bbox=(x, y, x + w, y + h + 110)).convert("RGB")

    unpatched, patched = capture_pair(
        build,
        root_bg=bg,
        after_build=open_menu,
        capture_fn=grab_with_dropdown,
    )
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


# ---------------------------------------------------------------------------
# 5. CTkTextbox
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("state", ["normal", "disabled"])
def test_ctk_textbox(request, state: str):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkTextbox:
        tb = ctk.CTkTextbox(
            root,
            width=260,
            height=120,
            corner_radius=10,
            border_width=2,
            bg_color=bg,
        )
        tb.insert("0.0", "Line 1: ctk-boost visual audit\nLine 2: Rounded textbox border\n" * 6)
        if state == "disabled":
            tb.configure(state="disabled")
        tb.pack(padx=12, pady=12)
        return tb

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


# ---------------------------------------------------------------------------
# 6. CTkScrollableFrame (vertical & horizontal with children)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("orientation", ["vertical", "horizontal"])
def test_ctk_scrollable_frame(request, orientation: str):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkScrollableFrame:
        sf = ctk.CTkScrollableFrame(
            root,
            width=240,
            height=140,
            corner_radius=10,
            border_width=2,
            label_text=f"Scroll ({orientation})",
            orientation=orientation,
            bg_color=bg,
        )
        sf.pack(padx=12, pady=12)
        for i in range(6):
            btn = ctk.CTkButton(sf, text=f"Item {i + 1}", width=100, height=28, corner_radius=6)
            if orientation == "vertical":
                btn.pack(pady=4, padx=6)
            else:
                btn.pack(side="left", padx=4, pady=6)
        return sf

    def grab_outer(root: ctk.CTk, widget: tk.Misc) -> Image.Image:
        # Capture the parent frame (which contains the border, label, and scrollbar).
        return capture_widget_image(root, getattr(widget, "_parent_frame", widget))

    unpatched, patched = capture_pair(build, root_bg=bg, capture_fn=grab_outer)
    assert_images_match(unpatched, patched, request.node.name)


# ---------------------------------------------------------------------------
# 7. CTkToplevel & CTkInputDialog
# ---------------------------------------------------------------------------


def test_ctk_toplevel(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkToplevel:
        root.withdraw()
        top = ctk.CTkToplevel(root, fg_color=bg)
        top.overrideredirect(True)
        top.geometry("260x140+200+200")
        top.attributes("-topmost", True)
        frame = ctk.CTkFrame(top, corner_radius=12, border_width=2, fg_color="#2a2d34", border_color="#4a5568")
        frame.pack(fill="both", expand=True, padx=12, pady=12)
        btn = ctk.CTkButton(frame, text="Confirm", corner_radius=8)
        btn.pack(expand=True, pady=12)
        return top

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name)


def test_ctk_input_dialog(request):
    def build(root: ctk.CTk) -> ctk.CTkInputDialog:
        root.withdraw()
        dialog = ctk.CTkInputDialog(
            text="Enter your workspace name:",
            title="Visual Audit Dialog",
        )
        dialog.overrideredirect(True)
        dialog.geometry("300x180+200+200")
        dialog.attributes("-topmost", True)
        # Prevent modal grab from blocking teardown under Xvfb.
        dialog.grab_release()
        return dialog

    def wait_for_widgets(root: ctk.CTk, widget: tk.Misc) -> None:
        deadline = time.monotonic() + 0.5
        while not hasattr(widget, "_entry") and time.monotonic() < deadline:
            time.sleep(0.01)
            root.update_idletasks()
            root.update()
        pump_ui(root, rounds=2, target=widget)

    unpatched, patched = capture_pair(build, after_build=wait_for_widgets)
    assert_images_match(unpatched, patched, request.node.name)
