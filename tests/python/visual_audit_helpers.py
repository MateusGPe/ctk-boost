"""Shared helpers for automated visual rendering audit tests (Xvfb + Pillow).

Provides root creation, widget/window screen capture, side-by-side diff artifact
generation, perceptual/exact-sample parity assertions, and patch-lifecycle setup.
"""

from __future__ import annotations

import re
import sys
import time
import tkinter as tk
from pathlib import Path
from typing import Callable

import customtkinter as ctk
import pytest
from PIL import Image, ImageChops, ImageDraw, ImageGrab, ImageStat

import ctk_boost

ARTIFACTS_DIR = Path(__file__).resolve().parent.parent / "artifacts"


def sanitize_name(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]+", "_", name).strip("_")


def create_root(
    appearance_mode: str = "Dark",
    widget_scaling: float = 1.0,
    bg_color: str | None = None,
) -> ctk.CTk:
    ctk.set_appearance_mode(appearance_mode)
    ctk.set_widget_scaling(widget_scaling)
    root = ctk.CTk()
    root.overrideredirect(True)
    root.geometry("+200+200")
    root.attributes("-topmost", True)
    if bg_color is not None:
        root.configure(fg_color=bg_color)
    return root


def pump_ui(root: tk.Misc, rounds: int = 2, target: tk.Misc | None = None) -> None:
    """Flush Tk geometry and CustomTkinter deferred draw callbacks."""
    toplevel = target.winfo_toplevel() if target is not None else root.winfo_toplevel()
    if toplevel.state() == "withdrawn":
        toplevel.deiconify()
    toplevel.lift()
    for _ in range(rounds):
        root.update_idletasks()
        root.update()
    if sys.platform == "win32":
        deadline = time.monotonic() + 0.5
        while not toplevel.winfo_ismapped() and time.monotonic() < deadline:
            time.sleep(0.01)
            root.update_idletasks()
            root.update()
        toplevel.attributes("-topmost", True)
        toplevel.lift()
        root.update_idletasks()
        root.update()


def _capture_widget_win32(widget: tk.Misc) -> Image.Image | None:
    """Capture a Tk widget directly via Win32 PrintWindow (immune to desktop occlusion)."""
    import ctypes
    from ctypes import wintypes

    GA_ROOT = 2
    PW_RENDERFULLCONTENT = 0x00000002
    DIB_RGB_COLORS = 0
    BI_RGB = 0
    RDW_INVALIDATE = 0x0001
    RDW_ALLCHILDREN = 0x0080
    RDW_UPDATENOW = 0x0100
    RDW_FLAGS = RDW_INVALIDATE | RDW_UPDATENOW | RDW_ALLCHILDREN

    def _dwm_settle(min_seconds: float = 0.05) -> None:
        t0 = time.monotonic()
        try:
            dwmapi = ctypes.windll.dwmapi
            dwmapi.DwmFlush.argtypes = []
            dwmapi.DwmFlush.restype = ctypes.c_long
            dwmapi.DwmFlush()
            dwmapi.DwmFlush()
        except OSError:
            pass
        remaining = min_seconds - (time.monotonic() - t0)
        if remaining > 0:
            time.sleep(remaining)

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [
            ("bmiHeader", BITMAPINFOHEADER),
            ("bmiColors", wintypes.DWORD * 3),
        ]

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32

    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.UpdateWindow.argtypes = [wintypes.HWND]
    user32.UpdateWindow.restype = wintypes.BOOL
    user32.RedrawWindow.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    user32.RedrawWindow.restype = wintypes.BOOL
    user32.GetWindowDC.argtypes = [wintypes.HWND]
    user32.GetWindowDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    user32.PrintWindow.restype = wintypes.BOOL

    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.GetDIBits.argtypes = [
        wintypes.HDC,
        wintypes.HBITMAP,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.UINT,
    ]
    gdi32.GetDIBits.restype = ctypes.c_int
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    gdi32.GdiFlush.argtypes = []
    gdi32.GdiFlush.restype = wintypes.BOOL

    widget_hwnd = int(widget.winfo_id())
    root_hwnd = user32.GetAncestor(widget_hwnd, GA_ROOT) or widget_hwnd

    last_crop: Image.Image | None = None
    for attempt in range(10):
        if attempt == 0:
            user32.UpdateWindow(root_hwnd)
            gdi32.GdiFlush()
            _dwm_settle(0.05)
        else:
            widget.update_idletasks()
            widget.update()
            user32.RedrawWindow(root_hwnd, None, None, RDW_FLAGS)
            gdi32.GdiFlush()
            _dwm_settle(0.03)

        root_rect = wintypes.RECT()
        widget_rect = wintypes.RECT()
        if not user32.GetWindowRect(root_hwnd, ctypes.byref(root_rect)):
            continue
        if not user32.GetWindowRect(widget_hwnd, ctypes.byref(widget_rect)):
            continue

        root_w = root_rect.right - root_rect.left
        root_h = root_rect.bottom - root_rect.top
        if root_w <= 0 or root_h <= 0:
            continue

        wnd_dc = None
        mem_dc = None
        hbmp = None
        old_obj = None
        full_img: Image.Image | None = None
        try:
            wnd_dc = user32.GetWindowDC(root_hwnd)
            if not wnd_dc:
                continue
            mem_dc = gdi32.CreateCompatibleDC(wnd_dc)
            if not mem_dc:
                continue
            hbmp = gdi32.CreateCompatibleBitmap(wnd_dc, root_w, root_h)
            if not hbmp:
                continue
            old_obj = gdi32.SelectObject(mem_dc, hbmp)

            ok = user32.PrintWindow(root_hwnd, mem_dc, PW_RENDERFULLCONTENT)
            if not ok:
                ok = user32.PrintWindow(root_hwnd, mem_dc, 0)
            if not ok:
                continue

            buf = ctypes.create_string_buffer(root_w * root_h * 4)
            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = root_w
            bmi.bmiHeader.biHeight = -root_h  # top-down DIB
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = BI_RGB

            rows = gdi32.GetDIBits(mem_dc, hbmp, 0, root_h, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
            if not rows:
                continue

            full_img = Image.frombuffer("RGB", (root_w, root_h), buf, "raw", "BGRX", 0, 1).copy()
        finally:
            if old_obj and mem_dc:
                gdi32.SelectObject(mem_dc, old_obj)
            if hbmp:
                gdi32.DeleteObject(hbmp)
            if mem_dc:
                gdi32.DeleteDC(mem_dc)
            if wnd_dc:
                user32.ReleaseDC(root_hwnd, wnd_dc)

        if full_img is None:
            continue

        left = max(0, widget_rect.left - root_rect.left)
        top = max(0, widget_rect.top - root_rect.top)
        right = min(root_w, widget_rect.right - root_rect.left)
        bottom = min(root_h, widget_rect.bottom - root_rect.top)
        if right <= left or bottom <= top:
            continue

        crop = full_img.crop((left, top, right, bottom))
        last_crop = crop
        if crop.getbbox() is not None:
            return crop

    return last_crop


def capture_widget_image(root: tk.Misc, widget: tk.Misc) -> Image.Image:
    """Flush Tk geometry/rendering and grab the exact bounding box of widget."""
    pump_ui(root, rounds=2, target=widget)
    if sys.platform == "win32":
        img = _capture_widget_win32(widget)
        if img is not None:
            return img
    x = widget.winfo_rootx()
    y = widget.winfo_rooty()
    w = max(1, widget.winfo_width())
    h = max(1, widget.winfo_height())
    return ImageGrab.grab(bbox=(x, y, x + w, y + h)).convert("RGB")


def save_diff_artifact(
    unpatched: Image.Image,
    patched: Image.Image,
    diff: Image.Image,
    test_name: str,
) -> Path:
    """Save a side-by-side [Unpatched | Patched | Amplified 10x Diff] PNG."""
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    amplified = diff.point(lambda p: min(255, p * 10))

    w, h = unpatched.size
    header_h = 20
    pad = 8
    out_w = max(w, 90)
    canvas_w = out_w * 3 + pad * 4
    canvas_h = max(h, 40) + header_h + pad * 2
    sheet = Image.new("RGB", (canvas_w, canvas_h), (24, 24, 24))
    draw = ImageDraw.Draw(sheet)

    panels = [
        ("Unpatched", unpatched),
        ("Patched", patched),
        ("Diff x10", amplified),
    ]
    for idx, (label, panel) in enumerate(panels):
        px = pad + idx * (out_w + pad)
        draw.text((px, 4), label, fill=(235, 235, 235))
        sheet.paste(panel, (px, header_h + pad))

    dest = ARTIFACTS_DIR / f"{sanitize_name(test_name)}_diff.png"
    sheet.save(dest)
    return dest


def _count_outliers(diff: Image.Image, tolerance: int) -> tuple[int, int]:
    """Return (outlier_pixel_count, total_pixel_count) where max channel delta > tolerance."""
    data = diff.get_flattened_data()
    total = len(data)
    outliers = sum(1 for r, g, b in data if r > tolerance or g > tolerance or b > tolerance)
    return outliers, total


def _format_diff_text_report(
    unpatched: Image.Image,
    patched: Image.Image,
    diff: Image.Image,
    aa_tolerance: int,
) -> list[str]:
    """Build a compact plain-text diagnostic summary of image differences for CI logs."""
    w, h = diff.size
    data = diff.get_flattened_data()

    max_delta = 0
    worst_idx = 0
    min_x, min_y = w, h
    max_x, max_y = -1, -1

    for idx, (r, g, b) in enumerate(data):
        d = r if r >= g and r >= b else (g if g >= b else b)
        if d > max_delta:
            max_delta = d
            worst_idx = idx
        if d > aa_tolerance:
            y, x = divmod(idx, w)
            if x < min_x:
                min_x = x
            if x > max_x:
                max_x = x
            if y < min_y:
                min_y = y
            if y > max_y:
                max_y = y

    wy, wx = divmod(worst_idx, w)
    u_worst = unpatched.getpixel((wx, wy))
    p_worst = patched.getpixel((wx, wy))
    lines = [
        f"  Image size={w}x{h}, max_delta={max_delta} at ({wx},{wy}): unpatched={u_worst} vs patched={p_worst}",
    ]
    if max_x >= min_x and max_y >= min_y:
        lines.append(
            f"  Outlier bbox (delta>{aa_tolerance}): ({min_x},{min_y})-({max_x},{max_y})"
        )

    # Compact ASCII heatmap of mean/max channel delta across a coarse grid.
    cols = min(24, w)
    rows = min(8, h)
    ramp = " .:-=+*#%@"
    lines.append(f"  ASCII diff map ({cols}x{rows}, '.'=0 .. '@'=255):")
    for gy in range(rows):
        y0 = gy * h // rows
        y1 = max(y0 + 1, (gy + 1) * h // rows)
        row_chars: list[str] = []
        for gx in range(cols):
            x0 = gx * w // cols
            x1 = max(x0 + 1, (gx + 1) * w // cols)
            cell_max = 0
            for yy in range(y0, y1):
                base = yy * w
                for xx in range(x0, x1):
                    r, g, b = data[base + xx]
                    d = r if r >= g and r >= b else (g if g >= b else b)
                    if d > cell_max:
                        cell_max = d
            level = min(len(ramp) - 1, (cell_max * (len(ramp) - 1) + 254) // 255)
            row_chars.append(ramp[level])
        lines.append("    |" + "".join(row_chars) + "|")

    return lines


def assert_images_match(
    unpatched: Image.Image,
    patched: Image.Image,
    test_name: str,
    *,
    mae_threshold: float = 2.5,
    max_outlier_ratio: float = 0.02,
    aa_tolerance: int = 15,
    sample_points: list[tuple[str, int, int]] | None = None,
) -> None:
    """Assert structural, perceptual, and exact-sample parity between widget captures."""
    assert unpatched.size == patched.size, (
        f"[{test_name}] Image size mismatch: unpatched={unpatched.size} vs patched={patched.size}"
    )

    diff = ImageChops.difference(unpatched, patched)
    stat = ImageStat.Stat(diff)
    mae = sum(stat.mean) / 3.0
    outliers, total = _count_outliers(diff, aa_tolerance)
    outlier_ratio = (outliers / total) if total > 0 else 0.0

    sample_failures: list[str] = []
    if sample_points:
        w, h = unpatched.size
        for label, sx, sy in sample_points:
            if 0 <= sx < w and 0 <= sy < h:
                u_px = unpatched.getpixel((sx, sy))
                p_px = patched.getpixel((sx, sy))
                if u_px != p_px:
                    sample_failures.append(f"{label}@({sx},{sy}): unpatched={u_px} != patched={p_px}")

    failed = bool(sample_failures) or mae > mae_threshold or outlier_ratio > max_outlier_ratio
    if failed:
        artifact = save_diff_artifact(unpatched, patched, diff, test_name)
        details = [
            f"[{test_name}] Visual parity check failed!",
            f"  MAE={mae:.3f} (limit {mae_threshold})",
            f"  Outliers (delta>{aa_tolerance})={outliers}/{total} ({outlier_ratio:.2%}, limit {max_outlier_ratio:.2%})",
        ]
        if sample_failures:
            details.append("  Sample mismatches: " + "; ".join(sample_failures))
        details.extend(_format_diff_text_report(unpatched, patched, diff, aa_tolerance))
        details.append(f"  Saved diff artifact: {artifact}")
        pytest.fail("\n".join(details))


def capture_pair(
    build_widget: Callable[[ctk.CTk], tk.Misc],
    *,
    appearance_mode: str = "Dark",
    widget_scaling: float = 1.0,
    root_bg: str | None = None,
    after_build: Callable[[ctk.CTk, tk.Misc], None] | None = None,
    capture_fn: Callable[[ctk.CTk, tk.Misc], Image.Image] | None = None,
) -> tuple[Image.Image, Image.Image]:
    """Render and capture a widget/window both unpatched and patched with ctk-boost."""
    results: list[Image.Image] = []
    grab = capture_fn or capture_widget_image
    for use_patch in (False, True):
        if ctk_boost.is_patched():
            ctk_boost.unpatch()
        if use_patch:
            ctk_boost.patch()

        root = create_root(
            appearance_mode=appearance_mode,
            widget_scaling=widget_scaling,
            bg_color=root_bg,
        )
        try:
            widget = build_widget(root)
            if after_build is not None:
                pump_ui(root, rounds=2)
                after_build(root, widget)
            img = grab(root, widget)
            results.append(img)
        finally:
            try:
                root.destroy()
            finally:
                if ctk_boost.is_patched():
                    ctk_boost.unpatch()

    return results[0], results[1]


@pytest.fixture(autouse=True)
def reset_ctk_globals():
    orig_ctk_hdr = ctk.CTk._deactivate_windows_window_header_manipulation
    orig_top_hdr = ctk.CTkToplevel._deactivate_windows_window_header_manipulation
    ctk.CTk._deactivate_windows_window_header_manipulation = True
    ctk.CTkToplevel._deactivate_windows_window_header_manipulation = True
    if ctk_boost.is_patched():
        ctk_boost.unpatch()
    ctk.set_appearance_mode("Dark")
    ctk.set_widget_scaling(1.0)
    try:
        yield
    finally:
        if ctk_boost.is_patched():
            ctk_boost.unpatch()
        ctk.set_appearance_mode("Dark")
        ctk.set_widget_scaling(1.0)
        ctk.CTk._deactivate_windows_window_header_manipulation = orig_ctk_hdr
        ctk.CTkToplevel._deactivate_windows_window_header_manipulation = orig_top_hdr
