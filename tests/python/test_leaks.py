"""Regression tests for nanobind Renderer and bridge cache reference leaks."""

from __future__ import annotations

import gc
import subprocess
import sys

import customtkinter as ctk
import pytest

import ctk_boost
from ctk_boost import _ctk_boost, bridge


def _assert_bridge_caches_empty() -> None:
    gc.collect()
    assert len(bridge._canvas_states) == 0, f"_canvas_states leaked: {len(bridge._canvas_states)}"
    assert len(bridge._corner_renderers) == 0, f"_corner_renderers leaked: {len(bridge._corner_renderers)}"
    assert len(bridge._corner_photo_cache) == 0, f"_corner_photo_cache leaked: {len(bridge._corner_photo_cache)}"
    assert len(bridge._dirty_by_interp) == 0, f"_dirty_by_interp leaked: {len(bridge._dirty_by_interp)}"
    assert len(bridge._scheduled_after) == 0, f"_scheduled_after leaked: {len(bridge._scheduled_after)}"
    assert len(bridge._interp_tokens) == 0, f"_interp_tokens leaked: {len(bridge._interp_tokens)}"
    assert len(bridge._interp_finalizers) == 0, f"_interp_finalizers leaked: {len(bridge._interp_finalizers)}"


def _count_live_renderers() -> int:
    gc.collect()
    return sum(1 for obj in gc.get_objects() if isinstance(obj, _ctk_boost.Renderer))


@pytest.fixture
def patched_ctk():
    was_patched = ctk_boost.is_patched()
    if not was_patched:
        ctk_boost.patch(on_incompatible="silent")
    yield
    if not was_patched and ctk_boost.is_patched():
        ctk_boost.unpatch()


def test_root_destroy_clears_caches_and_renderers_flushed(patched_ctk) -> None:
    def run() -> None:
        root = ctk.CTk()
        root.withdraw()
        for _ in range(10):
            ctk.CTkButton(root, text="LeakCheck", corner_radius=8).pack()
            ctk.CTkProgressBar(root, width=100, height=12, corner_radius=6).pack()
        root.update_idletasks()
        assert len(bridge._canvas_states) > 0
        assert len(bridge._corner_renderers) == 1
        root.destroy()

    run()
    _assert_bridge_caches_empty()
    assert _count_live_renderers() == 0


def test_root_destroy_clears_caches_with_pending_after_idle(patched_ctk) -> None:
    def run() -> None:
        root = ctk.CTk()
        root.withdraw()
        for _ in range(10):
            ctk.CTkFrame(root, width=48, height=48, corner_radius=8).pack()
        # Intentionally skip update_idletasks() so _dirty_by_interp / _scheduled_after are populated.
        assert len(bridge._dirty_by_interp) == 1
        assert len(bridge._scheduled_after) == 1
        root.destroy()

    run()
    _assert_bridge_caches_empty()
    assert _count_live_renderers() == 0


def test_destroyed_child_widget_released_before_flush(patched_ctk) -> None:
    root = ctk.CTk()
    root.withdraw()
    try:
        def create_and_destroy_child() -> None:
            frame = ctk.CTkFrame(root, width=60, height=60, corner_radius=10)
            frame.pack()
            # Dirty state is pending; do not flush yet.
            frame.destroy()

        create_and_destroy_child()
        gc.collect()
        assert len(bridge._canvas_states) == 0
        interp_addr = bridge.extract_interp_address(root)
        pending = bridge._dirty_by_interp.get(interp_addr)
        assert not pending, f"Destroyed child still retained in _dirty_by_interp: {pending}"
    finally:
        root.destroy()

    _assert_bridge_caches_empty()
    assert _count_live_renderers() == 0


def test_multiple_sequential_roots_and_toplevel_do_not_leak(patched_ctk) -> None:
    for _ in range(5):
        def run_one() -> None:
            root = ctk.CTk()
            root.withdraw()
            top = ctk.CTkToplevel(root)
            top.withdraw()
            for parent in (root, top):
                ctk.CTkButton(parent, text="Btn", corner_radius=8).pack()
                ctk.CTkSlider(parent, width=100, height=16).pack()
            root.update_idletasks()
            root.destroy()

        run_one()
        _assert_bridge_caches_empty()
        assert _count_live_renderers() == 0


@pytest.mark.parametrize(
    "scenario",
    [
        "exit_without_destroy_or_unpatch",
        "exit_without_flush_destroy_or_unpatch",
        "exit_after_destroy_without_unpatch",
    ],
)
def test_subprocess_exit_reports_no_nanobind_leaks(scenario: str) -> None:
    scripts = {
        "exit_without_destroy_or_unpatch": """
import customtkinter as ctk, ctk_boost
ctk_boost.patch(on_incompatible="silent")
root = ctk.CTk()
root.withdraw()
for _ in range(40):
    ctk.CTkFrame(root, width=40, height=40, corner_radius=8).pack()
    ctk.CTkButton(root, text="x", corner_radius=8).pack()
root.update_idletasks()
""",
        "exit_without_flush_destroy_or_unpatch": """
import customtkinter as ctk, ctk_boost
ctk_boost.patch(on_incompatible="silent")
root = ctk.CTk()
root.withdraw()
for _ in range(40):
    ctk.CTkFrame(root, width=40, height=40, corner_radius=8).pack()
""",
        "exit_after_destroy_without_unpatch": """
import customtkinter as ctk, ctk_boost
ctk_boost.patch(on_incompatible="silent")
for _ in range(3):
    root = ctk.CTk()
    root.withdraw()
    for _ in range(20):
        ctk.CTkButton(root, text="x", corner_radius=8).pack()
        ctk.CTkProgressBar(root, width=80, height=10).pack()
    root.update_idletasks()
    root.destroy()
""",
    }
    proc = subprocess.run(
        [sys.executable, "-c", scripts[scenario]],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}"
    assert "nanobind: leaked" not in proc.stderr, f"Leak detected in {scenario}:\n{proc.stderr}"
    assert "nanobind: leaked" not in proc.stdout, f"Leak detected in {scenario}:\n{proc.stdout}"
