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


def pump_ui(root: tk.Misc, rounds: int = 2) -> None:
    """Flush Tk geometry and CustomTkinter deferred draw callbacks."""
    root.lift()
    for _ in range(rounds):
        root.update_idletasks()
        root.update()
    if sys.platform == "win32":
        # Allow Windows DWM compositor to present overrideredirect windows before screen grab.
        root.attributes("-topmost", True)
        root.lift()
        root.update_idletasks()
        root.update()
        time.sleep(0.05)
        root.update_idletasks()
        root.update()


def capture_widget_image(root: tk.Misc, widget: tk.Misc) -> Image.Image:
    """Flush Tk geometry/rendering and grab the exact screen bounding box of widget."""
    pump_ui(root, rounds=2)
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
    if ctk_boost.is_patched():
        ctk_boost.unpatch()
    ctk.set_appearance_mode("Dark")
    ctk.set_widget_scaling(1.0)
    yield
    if ctk_boost.is_patched():
        ctk_boost.unpatch()
    ctk.set_appearance_mode("Dark")
    ctk.set_widget_scaling(1.0)
