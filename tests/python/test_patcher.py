"""Tests for ctk-boost monkey-patching of CustomTkinter DrawEngine and CTkCanvas."""

import tkinter as tk
import pytest
import customtkinter as ctk
from customtkinter.windows.widgets.core_rendering import DrawEngine, CTkCanvas


@pytest.fixture
def clean_patch():
    import ctk_boost

    if ctk_boost.is_patched():
        ctk_boost.unpatch()
    yield ctk_boost
    if ctk_boost.is_patched():
        ctk_boost.unpatch()


@pytest.fixture(scope="module")
def ctk_root():
    root = ctk.CTk()
    root.withdraw()
    yield root
    root.destroy()


def test_patch_unpatch_and_idempotency(clean_patch):
    ctk_boost = clean_patch

    orig_draw = DrawEngine.draw_rounded_rect_with_border
    orig_progress = DrawEngine.draw_rounded_progress_bar_with_border
    orig_slider = DrawEngine.draw_rounded_slider_with_border_and_button
    orig_scrollbar = DrawEngine.draw_rounded_scrollbar
    orig_vsplit = DrawEngine.draw_rounded_rect_with_border_vertical_split
    orig_itemconfig = CTkCanvas.itemconfig
    orig_itemconfigure = CTkCanvas.itemconfigure
    orig_configure = CTkCanvas.configure

    assert ctk_boost.is_patched() is False

    ctk_boost.patch()
    assert ctk_boost.is_patched() is True
    patched_draw = DrawEngine.draw_rounded_rect_with_border
    patched_itemconfig = CTkCanvas.itemconfig
    assert patched_draw is not orig_draw
    assert DrawEngine.draw_rounded_progress_bar_with_border is not orig_progress
    assert DrawEngine.draw_rounded_slider_with_border_and_button is not orig_slider
    assert DrawEngine.draw_rounded_scrollbar is not orig_scrollbar
    assert DrawEngine.draw_rounded_rect_with_border_vertical_split is not orig_vsplit
    assert patched_itemconfig is not orig_itemconfig

    # Calling patch() again must be idempotent (no double-wrapping)
    ctk_boost.patch()
    assert DrawEngine.draw_rounded_rect_with_border is patched_draw
    assert CTkCanvas.itemconfig is patched_itemconfig

    ctk_boost.unpatch()
    assert ctk_boost.is_patched() is False
    assert DrawEngine.draw_rounded_rect_with_border is orig_draw
    assert DrawEngine.draw_rounded_progress_bar_with_border is orig_progress
    assert DrawEngine.draw_rounded_slider_with_border_and_button is orig_slider
    assert DrawEngine.draw_rounded_scrollbar is orig_scrollbar
    assert DrawEngine.draw_rounded_rect_with_border_vertical_split is orig_vsplit
    assert CTkCanvas.itemconfig is orig_itemconfig
    assert CTkCanvas.itemconfigure is orig_itemconfigure
    assert CTkCanvas.configure is orig_configure

    # Calling unpatch() again must be a safe no-op
    ctk_boost.unpatch()
    assert ctk_boost.is_patched() is False


def test_ctk_frame_and_button_render_with_patch(clean_patch, ctk_root):
    ctk_boost = clean_patch
    ctk_boost.patch()

    frame = ctk.CTkFrame(
        ctk_root,
        width=160,
        height=80,
        corner_radius=12,
        border_width=3,
        fg_color="#1f6aa5",
        border_color="#ffffff",
    )
    frame.pack()
    ctk_root.update_idletasks()

    # Canvas should contain the ctk_boost_surface PhotoImage item
    surface_items = frame._canvas.find_withtag("ctk_boost_surface")
    assert len(surface_items) == 1
    assert frame._canvas.type(surface_items[0]) == "image"

    # Reconfiguring color and geometry reuses the same surface item
    frame.configure(fg_color="#228833", width=180, height=90)
    ctk_root.update_idletasks()
    assert frame._canvas.find_withtag("ctk_boost_surface") == surface_items

    # Transparent fg_color should still succeed cleanly
    frame.configure(fg_color="transparent")
    ctk_root.update_idletasks()
    assert len(frame._canvas.find_withtag("ctk_boost_surface")) == 1

    # CTkButton with text preserves text item above ctk_boost_surface
    btn = ctk.CTkButton(ctk_root, text="Hello", corner_radius=8, width=120, height=36)
    btn.pack()
    ctk_root.update_idletasks()
    btn_surface = btn._canvas.find_withtag("ctk_boost_surface")
    assert len(btn_surface) == 1
    assert btn._text_label is not None

    frame.destroy()
    btn.destroy()


def test_named_tk_color_resolution(clean_patch, ctk_root):
    ctk_boost = clean_patch
    ctk_boost.patch()

    frame = ctk.CTkFrame(
        ctk_root,
        width=100,
        height=50,
        corner_radius=8,
        border_width=2,
        fg_color="red",
        border_color="gray20",
    )
    frame.pack()
    ctk_root.update_idletasks()

    assert len(frame._canvas.find_withtag("ctk_boost_surface")) == 1
    frame.destroy()


def test_fallback_for_unsupported_methods(clean_patch, ctk_root):
    ctk_boost = clean_patch
    ctk_boost.patch()

    canvas = CTkCanvas(ctk_root, width=60, height=60, highlightthickness=0)
    engine = DrawEngine(canvas)
    # draw_checkmark is not patched and should run normally
    result = engine.draw_checkmark(60, 60, 20)
    assert isinstance(result, bool)
    canvas.destroy()


def test_new_widgets_render_with_patch(clean_patch, ctk_root):
    ctk_boost = clean_patch
    ctk_boost.patch()

    pb = ctk.CTkProgressBar(ctk_root, width=160, height=14, corner_radius=7)
    pb.set(0.6)
    pb.pack()

    sl = ctk.CTkSlider(ctk_root, width=160, from_=0.0, to=1.0)
    sl.set(0.4)
    sl.pack()

    sb = ctk.CTkScrollbar(ctk_root, height=120)
    sb.set(0.2, 0.7)
    sb.pack()

    opt = ctk.CTkOptionMenu(ctk_root, values=["A", "B", "C"], corner_radius=8)
    opt.pack()

    cb = ctk.CTkComboBox(ctk_root, values=["X", "Y", "Z"], corner_radius=8)
    cb.pack()

    ctk_root.update_idletasks()

    for w in (pb, sl, sb, opt, cb):
        surface_items = w._canvas.find_withtag("ctk_boost_surface")
        assert len(surface_items) == 1, f"{type(w).__name__} missing ctk_boost_surface"
        assert w._canvas.type(surface_items[0]) == "image"

    for w in (pb, sl, sb, opt, cb):
        w.destroy()


def test_photo_reuse_and_coalesced_redraw(clean_patch, ctk_root):
    from ctk_boost import bridge

    ctk_boost = clean_patch
    ctk_boost.patch()
    bridge.set_profiling_enabled(True)
    bridge.reset_profile_stats()

    frame = ctk.CTkFrame(
        ctk_root,
        width=400,
        height=300,
        corner_radius=12,
        border_width=2,
        fg_color="#1f6aa5",
        border_color="#ffffff",
    )
    frame.pack()
    ctk_root.update_idletasks()

    st = bridge.get_state(frame._canvas)
    assert st is not None
    initial_photo = st.photo
    initial_stats = bridge.get_profile_stats()
    assert initial_stats["photo_realloc_count"] == 1

    # Multiple rapid size/color mutations before idle should reuse PhotoImage and coalesce renders
    bridge.reset_profile_stats()
    for i in range(10):
        frame.configure(width=400 + i, height=300 + i, fg_color="#228833" if i % 2 else "#336699")
    ctk_root.update_idletasks()

    after_stats = bridge.get_profile_stats()
    assert st.photo is initial_photo
    assert after_stats["photo_realloc_count"] == 0
    assert after_stats["py_render_calls"] == 1

    frame.destroy()
    bridge.set_profiling_enabled(False)
