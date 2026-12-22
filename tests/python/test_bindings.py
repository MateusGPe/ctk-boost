"""Tests for the _ctk_boost nanobind extension module and Tk PhotoImage blitting."""

import tkinter as tk
import pytest


def _read_bgra(buf: memoryview, stride: int, x: int, y: int) -> tuple[int, int, int, int]:
    """Return (R, G, B, A) from a PRGB32 little-endian [B, G, R, A] buffer."""
    off = y * stride + x * 4
    b, g, r, a = buf[off], buf[off + 1], buf[off + 2], buf[off + 3]
    return (r, g, b, a)


@pytest.fixture(scope="module")
def tk_root():
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        # Windows Tcl/Tk occasionally fails with invalid command name "tcl_findLibrary"
        # right after a previous root was destroyed in the same process.
        if "tcl_findLibrary" not in str(exc):
            raise
        root = tk.Tk()
    root.withdraw()
    yield root
    root.destroy()


def test_parse_color():
    from ctk_boost import _ctk_boost

    assert _ctk_boost.parse_color("#1f6aa5") == (0x1F, 0x6A, 0xA5, 255)
    assert _ctk_boost.parse_color("#f0a") == (255, 0, 170, 255)
    assert _ctk_boost.parse_color("transparent") == (0, 0, 0, 0)
    assert _ctk_boost.parse_color("rgba(10, 20, 30, 0.5)") == (10, 20, 30, 128)
    assert _ctk_boost.parse_color("not-a-color") is None
    assert _ctk_boost.parse_color("red") is None


def test_render_rounded_rect_buffer_and_pixels():
    from ctk_boost import _ctk_boost

    r = _ctk_boost.Renderer()
    ok = r.render_rounded_rect(
        width=100,
        height=60,
        corner_radius=18.0,
        border_width=6.0,
        fill_color="#14a050",
        border_color="#f02828",
        bg_color="#0a0a0a",
    )
    assert ok is True
    assert r.width == 100
    assert r.height == 60
    assert r.stride >= 400

    mv = r.buffer()
    assert isinstance(mv, memoryview)
    assert len(mv) == r.stride * r.height

    assert _read_bgra(mv, r.stride, 0, 0) == (10, 10, 10, 255)
    assert _read_bgra(mv, r.stride, 50, 30) == (0x14, 0xA0, 0x50, 255)
    assert _read_bgra(mv, r.stride, 50, 3) == (0xF0, 0x28, 0x28, 255)
    assert _read_bgra(mv, r.stride, 50, 10) == (0x14, 0xA0, 0x50, 255)


def test_render_independent_corner_radii():
    from ctk_boost import _ctk_boost

    r = _ctk_boost.Renderer()
    ok = r.render_rounded_rect_radii(
        width=80,
        height=40,
        tl=20.0,
        tr=0.0,
        br=20.0,
        bl=0.0,
        border_width=0.0,
        fill_color="#ffffff",
        border_color="#000000",
        bg_color="#000000",
    )
    assert ok is True
    mv = r.buffer()
    assert _read_bgra(mv, r.stride, 0, 0) == (0, 0, 0, 255)
    assert _read_bgra(mv, r.stride, 79, 0) == (255, 255, 255, 255)
    assert _read_bgra(mv, r.stride, 79, 39) == (0, 0, 0, 255)
    assert _read_bgra(mv, r.stride, 0, 39) == (255, 255, 255, 255)


def test_render_edge_cases():
    from ctk_boost import _ctk_boost

    r = _ctk_boost.Renderer()
    # 1x1 canvas
    assert r.render_rounded_rect(1, 1, 0.0, 0.0, "#abcdef", "#000000", "#000000") is True
    assert _read_bgra(r.buffer(), r.stride, 0, 0) == (0xAB, 0xCD, 0xEF, 255)

    # Invalid dimensions
    with pytest.raises(ValueError):
        r.render_rounded_rect(0, 10, 0.0, 0.0, "#ffffff", "#000000", "#000000")

    with pytest.raises(ValueError):
        r.render_rounded_rect(-5, 10, 0.0, 0.0, "#ffffff", "#000000", "#000000")

    # Buffer before any valid render
    empty = _ctk_boost.Renderer()
    assert empty.width == 0
    assert empty.height == 0
    assert empty.buffer() is None


def test_blit_to_photo_roundtrip(tk_root):
    from ctk_boost import _ctk_boost

    photo = tk.PhotoImage(master=tk_root, width=64, height=40)
    r = _ctk_boost.Renderer()
    assert r.render_rounded_rect(
        width=64,
        height=40,
        corner_radius=12.0,
        border_width=4.0,
        fill_color="#2288dd",
        border_color="#ff5500",
        bg_color="#112233",
    )

    interp_addr = int(tk_root.tk.interpaddr())
    r.blit_to_photo(interp_addr, str(photo), 0, 0)

    # photo.get returns (r, g, b) tuple in Tk 8.6+
    assert tuple(int(c) for c in photo.get(32, 20)) == (0x22, 0x88, 0xDD)
    assert tuple(int(c) for c in photo.get(32, 2)) == (0xFF, 0x55, 0x00)
    assert tuple(int(c) for c in photo.get(0, 0)) == (0x11, 0x22, 0x33)


def test_blit_to_photo_invalid_handle(tk_root):
    from ctk_boost import _ctk_boost

    r = _ctk_boost.Renderer()
    r.render_rounded_rect(10, 10, 0.0, 0.0, "#ffffff", "#000000", "#000000")
    interp_addr = int(tk_root.tk.interpaddr())

    with pytest.raises(ValueError):
        r.blit_to_photo(0, "nonexistent", 0, 0)

    with pytest.raises(ValueError):
        r.blit_to_photo(interp_addr, "definitely_missing_photo_name", 0, 0)


def test_render_new_primitives():
    from ctk_boost import _ctk_boost

    r = _ctk_boost.Renderer()

    assert r.render_progress_bar(
        width=200,
        height=20,
        corner_radius=8.0,
        border_width=0.0,
        progress_value_1=0.0,
        progress_value_2=0.5,
        vertical=False,
        reverse=False,
        fill_color="#202020",
        border_color="#000000",
        progress_color="#0096ff",
        bg_color="#000000",
    )
    mv = r.buffer()
    assert _read_bgra(mv, r.stride, 50, 10) == (0x00, 0x96, 0xFF, 255)
    assert _read_bgra(mv, r.stride, 150, 10) == (0x20, 0x20, 0x20, 255)

    assert r.render_slider(
        width=200,
        height=24,
        corner_radius=8.0,
        border_width=0.0,
        button_length=20.0,
        button_corner_radius=10.0,
        slider_value=0.5,
        vertical=False,
        fill_color="#303030",
        border_color="#000000",
        progress_color="#228855",
        button_color="#f0f0f0",
        bg_color="#000000",
    )
    mv = r.buffer()
    assert _read_bgra(mv, r.stride, 100, 12) == (0xF0, 0xF0, 0xF0, 255)

    assert r.render_scrollbar(
        width=16,
        height=200,
        corner_radius=6.0,
        border_spacing=2.0,
        start_value=0.25,
        end_value=0.75,
        vertical=True,
        scrollbar_color="#78828c",
        border_color="#00000000",
        bg_color="#101010",
    )
    mv = r.buffer()
    assert _read_bgra(mv, r.stride, 8, 100) == (0x78, 0x82, 0x8C, 255)
    assert _read_bgra(mv, r.stride, 8, 10) == (0x10, 0x10, 0x10, 255)

    assert r.render_vertical_split_rect(
        width=160,
        height=40,
        corner_radius=8.0,
        border_width=0.0,
        left_section_width=120.0,
        left_fill_color="#1e64c8",
        left_border_color="#000000",
        right_fill_color="#c8501e",
        right_border_color="#000000",
        bg_color="#000000",
    )
    mv = r.buffer()
    assert _read_bgra(mv, r.stride, 60, 20) == (0x1E, 0x64, 0xC8, 255)
    assert _read_bgra(mv, r.stride, 140, 20) == (0xC8, 0x50, 0x1E, 255)


def test_capacity_properties_and_stale_strip_clear(tk_root):
    from ctk_boost import _ctk_boost

    photo = tk.PhotoImage(master=tk_root, width=128, height=128)
    r = _ctk_boost.Renderer()
    interp_addr = int(tk_root.tk.interpaddr())

    assert r.render_rounded_rect(100, 80, 0.0, 0.0, "#ff0000", "#000000", "#000000")
    assert r.cap_width >= 100
    assert r.cap_height >= 80
    r.blit_to_photo(interp_addr, str(photo), 0, 0, 0, 0)
    assert tuple(int(c) for c in photo.get(95, 75)) == (255, 0, 0)

    # Shrink inside same photo and clear stale strip [50..100, 0..80] & [0..50, 40..80]
    assert r.render_rounded_rect(50, 40, 0.0, 0.0, "#00ff00", "#000000", "#000000")
    r.blit_to_photo(interp_addr, str(photo), 0, 0, 100, 80)
    assert tuple(int(c) for c in photo.get(25, 20)) == (0, 255, 0)
    assert photo.transparency_get(95, 75) is True
    assert photo.transparency_get(25, 60) is True
