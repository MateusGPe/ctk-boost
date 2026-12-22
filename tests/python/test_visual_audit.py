"""Automated visual rendering audit suite for ctk-boost using Xvfb and Pillow.

Compares unpatched CustomTkinter (ground truth) against ctk-boost-patched output
across widget types, corner radii, border widths, DPI scaling, appearance modes,
extreme geometries, and dynamic state updates.

Run with:
    xvfb-run -a -s "-screen 0 1280x1024x24" pytest tests/python/test_visual_audit.py -v
"""

from __future__ import annotations

import re
import tkinter as tk
from pathlib import Path
from typing import Any, Callable

import customtkinter as ctk
import pytest
from PIL import Image, ImageChops, ImageDraw, ImageGrab, ImageStat

import ctk_boost

ARTIFACTS_DIR = Path(__file__).resolve().parent.parent / "artifacts"


def _sanitize_name(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]+", "_", name).strip("_")


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    s = hex_color.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


def _create_root(
    appearance_mode: str = "Dark",
    widget_scaling: float = 1.0,
    bg_color: str | None = None,
) -> ctk.CTk:
    ctk.set_appearance_mode(appearance_mode)
    ctk.set_widget_scaling(widget_scaling)
    root = ctk.CTk()
    root.overrideredirect(True)
    root.geometry("+0+0")
    root.attributes("-topmost", True)
    if bg_color is not None:
        root.configure(fg_color=bg_color)
    return root


def capture_widget_image(root: tk.Misc, widget: tk.Misc) -> Image.Image:
    """Flush Tk geometry/rendering and grab the exact screen bounding box of widget."""
    root.lift()
    root.update_idletasks()
    root.update()
    # Second pump ensures CustomTkinter deferred draw callbacks complete under Xvfb.
    root.update_idletasks()
    root.update()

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

    dest = ARTIFACTS_DIR / f"{_sanitize_name(test_name)}_diff.png"
    sheet.save(dest)
    return dest


def _count_outliers(diff: Image.Image, tolerance: int) -> tuple[int, int]:
    """Return (outlier_pixel_count, total_pixel_count) where max channel delta > tolerance."""
    data = diff.get_flattened_data()
    total = len(data)
    outliers = sum(1 for r, g, b in data if r > tolerance or g > tolerance or b > tolerance)
    return outliers, total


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
        details.append(f"  Saved diff artifact: {artifact}")
        pytest.fail("\n".join(details))


def capture_pair(
    build_widget: Callable[[ctk.CTk], tk.Misc],
    *,
    appearance_mode: str = "Dark",
    widget_scaling: float = 1.0,
    root_bg: str | None = None,
    after_build: Callable[[ctk.CTk, tk.Misc], None] | None = None,
) -> tuple[Image.Image, Image.Image]:
    """Render and capture a widget both unpatched and patched with ctk-boost."""
    results: list[Image.Image] = []
    for use_patch in (False, True):
        if ctk_boost.is_patched():
            ctk_boost.unpatch()
        if use_patch:
            ctk_boost.patch()

        root = _create_root(
            appearance_mode=appearance_mode,
            widget_scaling=widget_scaling,
            bg_color=root_bg,
        )
        try:
            widget = build_widget(root)
            if after_build is not None:
                root.update_idletasks()
                root.update()
                after_build(root, widget)
            img = capture_widget_image(root, widget)
            results.append(img)
        finally:
            root.destroy()
            if ctk_boost.is_patched():
                ctk_boost.unpatch()

    return results[0], results[1]


@pytest.fixture(autouse=True)
def _reset_ctk_globals():
    if ctk_boost.is_patched():
        ctk_boost.unpatch()
    ctk.set_appearance_mode("Dark")
    ctk.set_widget_scaling(1.0)
    yield
    if ctk_boost.is_patched():
        ctk_boost.unpatch()
    ctk.set_appearance_mode("Dark")
    ctk.set_widget_scaling(1.0)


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

    # Large corner radii (r>=25) trigger Tk's flat-shoulder font-shape glyph artifact
    # while Blend2D draws a true smooth curve, slightly raising edge-AA outlier count.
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
# 2. CTkButton: states, pill shape, border+fill, text legibility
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
# 3. Other widgets: Entry, CheckBox, Switch, Slider, ProgressBar, Scrollbar
# ---------------------------------------------------------------------------


def test_ctk_entry(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkEntry:
        entry = ctk.CTkEntry(root, width=200, height=36, corner_radius=8, border_width=2, bg_color=bg)
        entry.insert(0, "Hello ctk-boost")
        entry.pack(padx=12, pady=12)
        return entry

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


def test_ctk_checkbox(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkCheckBox:
        cb = ctk.CTkCheckBox(root, text="Enable Blend2D", bg_color=bg)
        cb.select()
        cb.pack(padx=12, pady=12)
        return cb

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


def test_ctk_switch(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkSwitch:
        sw = ctk.CTkSwitch(root, text="Dark Theme", bg_color=bg)
        sw.select()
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


@pytest.mark.parametrize("slider_val", [0.0, 0.5, 1.0])
def test_ctk_slider(request, slider_val: float):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkSlider:
        sl = ctk.CTkSlider(root, width=200, height=20, from_=0.0, to=1.0, bg_color=bg)
        sl.set(slider_val)
        sl.pack(padx=12, pady=12)
        return sl

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


@pytest.mark.parametrize("value", [0.0, 0.5, 1.0])
def test_ctk_progress_bar(request, value: float):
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


def test_ctk_scrollbar(request):
    bg = "#202020"

    def build(root: ctk.CTk) -> ctk.CTkScrollbar:
        sb = ctk.CTkScrollbar(root, height=140, width=16, bg_color=bg)
        sb.set(0.2, 0.7)
        sb.pack(padx=12, pady=12)
        return sb

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


def test_ctk_segmented_button(request):
    bg = "#2b2b2b"

    def build(root: ctk.CTk) -> ctk.CTkSegmentedButton:
        seg = ctk.CTkSegmentedButton(root, values=["Dark", "Light"], corner_radius=8, bg_color=bg)
        seg.set("Dark")
        seg.pack(padx=12, pady=12)
        return seg

    unpatched, patched = capture_pair(build, root_bg=bg)
    assert_images_match(unpatched, patched, request.node.name, sample_points=[("bg_tl", 0, 0)])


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
    # Crop to the top tab strip + upper frame border so the large body cannot dilute tab diffs.
    w, h = unpatched.size
    strip_h = min(h, 52)
    assert_images_match(
        unpatched.crop((0, 0, w, strip_h)),
        patched.crop((0, 0, w, strip_h)),
        request.node.name,
        sample_points=[("bg_tl", 0, 0)],
    )


# ---------------------------------------------------------------------------
# 4. Edge cases & geometry clamping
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
        # Micro-widgets (e.g. 4x4) are dominated by rounded AA corner pixels.
        mae_limit, outlier_limit = 5.0, 0.15
    elif radius > min(w, h) / 2:
        # Clamped pill radius highlights Tk's legacy corner polygon vs Blend2D curve.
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
# 5. High-DPI scaling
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
# 6. Light vs Dark mode & transparent / parent-matched bg_color
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode,bg", [("Light", "#ebebeb"), ("Dark", "#242424")])
def test_appearance_modes(request, mode: str, bg: str):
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


# ---------------------------------------------------------------------------
# 7. Dynamic state updates & unpatch restoration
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

    # Baseline unpatched capture
    root1 = _create_root(bg_color=bg)
    try:
        baseline = capture_widget_image(root1, build(root1))
    finally:
        root1.destroy()

    # Patch, verify active, then unpatch and capture again
    ctk_boost.patch()
    assert ctk_boost.is_patched()
    ctk_boost.unpatch()
    assert not ctk_boost.is_patched()

    root2 = _create_root(bg_color=bg)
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
