"""Tests for ctk-boost CustomTkinter compatibility probing and fallback policies."""

from __future__ import annotations

import warnings
from typing import Any

import pytest

import ctk_boost
from ctk_boost import (
    CompatibilityReport,
    IncompatibleCTkError,
    check_compatibility,
)
from ctk_boost import compat as compat_mod
from ctk_boost import patcher as patcher_mod


class _FakeCanvas:
    def itemconfig(self, tag_or_id: Any, *args: Any, **kwargs: Any) -> Any:
        return ("orig_itemconfig", tag_or_id, args, kwargs)

    def itemconfigure(self, tagOrId: Any, cnf: Any = None, **kw: Any) -> Any:
        return ("orig_itemconfigure", tagOrId, cnf, kw)

    def configure(self, cnf: Any = None, **kw: Any) -> Any:
        return ("orig_configure", cnf, kw)

    def config(self, cnf: Any = None, **kw: Any) -> Any:
        return ("orig_config", cnf, kw)


class _FakeDrawEngine:
    def draw_background_corners(self, width: Any, height: Any) -> bool:
        return True

    def draw_rounded_rect_with_border(
        self,
        width: Any,
        height: Any,
        corner_radius: Any,
        border_width: Any,
        overwrite_preferred_drawing_method: str | None = None,
    ) -> bool:
        return True

    def draw_rounded_progress_bar_with_border(
        self,
        width: Any,
        height: Any,
        corner_radius: Any,
        border_width: Any,
        progress_value_1: float,
        progress_value_2: float,
        orientation: str,
    ) -> bool:
        return True

    def draw_rounded_slider_with_border_and_button(
        self,
        width: Any,
        height: Any,
        corner_radius: Any,
        border_width: Any,
        button_length: Any,
        button_corner_radius: Any,
        slider_value: float,
        orientation: str,
    ) -> bool:
        return True

    def draw_rounded_scrollbar(
        self,
        width: Any,
        height: Any,
        corner_radius: Any,
        border_spacing: Any,
        start_value: float,
        end_value: float,
        orientation: str,
    ) -> bool:
        return True

    def draw_rounded_rect_with_border_vertical_split(
        self,
        width: Any,
        height: Any,
        corner_radius: Any,
        border_width: Any,
        left_section_width: Any,
    ) -> bool:
        return True


@pytest.fixture
def clean_patcher():
    if ctk_boost.is_patched():
        ctk_boost.unpatch()
    yield
    if ctk_boost.is_patched():
        ctk_boost.unpatch()


def test_real_ctk_compatibility_report():
    report = check_compatibility()
    assert isinstance(report, CompatibilityReport)
    assert report.ctk_version is not None
    assert report.in_tested_range is True
    assert report.critical_ok is True
    assert report.is_compatible is True
    assert report.can_patch is True
    assert report.skipped_hooks == {}
    assert "CTkCanvas.itemconfig" in report.compatible_hooks
    assert "DrawEngine.draw_rounded_rect_with_border" in report.compatible_hooks


def test_version_range_parsing():
    assert compat_mod.parse_version_tuple("5.2.2") == (5, 2, 2)
    assert compat_mod.parse_version_tuple("6.0.0") == (6, 0, 0)
    assert compat_mod.parse_version_tuple("6.1.0rc1") == (6, 1, 0)
    assert compat_mod.parse_version_tuple("invalid") is None
    assert compat_mod.is_version_in_tested_range("5.0.0") is True
    assert compat_mod.is_version_in_tested_range("6.9.9") is True
    assert compat_mod.is_version_in_tested_range("4.6.3") is False
    assert compat_mod.is_version_in_tested_range("7.0.0") is False


def test_missing_ctk_import_policies(clean_patcher, monkeypatch):
    def failing_loader():
        raise ModuleNotFoundError("No module named 'customtkinter'")

    monkeypatch.setattr(
        patcher_mod,
        "probe_compatibility",
        lambda: compat_mod.probe_compatibility(loader=failing_loader),
    )

    with pytest.warns(RuntimeWarning, match="Failed to import CustomTkinter"):
        report = ctk_boost.patch()
    assert report.import_error is not None
    assert report.can_patch is False
    assert ctk_boost.is_patched() is False

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        report_silent = ctk_boost.patch(on_incompatible="silent")
    assert caught == []
    assert report_silent.import_error is not None
    assert ctk_boost.is_patched() is False

    with pytest.raises(IncompatibleCTkError) as exc_info:
        ctk_boost.patch(on_incompatible="raise")
    assert exc_info.value.report is not None
    assert exc_info.value.report.import_error is not None
    assert ctk_boost.is_patched() is False


def test_outside_tested_range_still_patches_with_warning(clean_patcher, monkeypatch):
    fake_canvas_cls = type("CTkCanvas", (_FakeCanvas,), {})
    fake_engine_cls = type("DrawEngine", (_FakeDrawEngine,), {})

    monkeypatch.setattr(
        patcher_mod,
        "probe_compatibility",
        lambda: compat_mod.probe_compatibility(
            loader=lambda: ("8.1.0", fake_canvas_cls, fake_engine_cls)
        ),
    )

    with pytest.warns(RuntimeWarning, match="outside the tested range"):
        report = ctk_boost.patch()

    assert ctk_boost.is_patched() is True
    assert report.ctk_version == "8.1.0"
    assert report.in_tested_range is False
    assert report.critical_ok is True
    assert "DrawEngine.draw_rounded_rect_with_border" in report.patched_hooks


def test_partial_patch_when_single_draw_engine_method_incompatible(clean_patcher, monkeypatch):
    class _BrokenScrollbarEngine(_FakeDrawEngine):
        def draw_rounded_scrollbar(self, width: Any, height: Any, totally_renamed: Any) -> bool:
            return False

    fake_canvas_cls = type("CTkCanvas", (_FakeCanvas,), {})
    fake_engine_cls = type("DrawEngine", (_BrokenScrollbarEngine,), {})
    orig_scrollbar = fake_engine_cls.draw_rounded_scrollbar

    monkeypatch.setattr(
        patcher_mod,
        "probe_compatibility",
        lambda: compat_mod.probe_compatibility(
            loader=lambda: ("6.5.0", fake_canvas_cls, fake_engine_cls)
        ),
    )

    with pytest.warns(RuntimeWarning, match="draw_rounded_scrollbar"):
        report = ctk_boost.patch()

    assert ctk_boost.is_patched() is True
    assert report.critical_ok is True
    assert report.is_compatible is False
    assert "DrawEngine.draw_rounded_scrollbar" in report.skipped_hooks
    assert "DrawEngine.draw_rounded_scrollbar" not in report.patched_hooks
    assert "DrawEngine.draw_rounded_rect_with_border" in report.patched_hooks
    assert fake_engine_cls.draw_rounded_scrollbar is orig_scrollbar

    ctk_boost.unpatch()
    assert ctk_boost.is_patched() is False


def test_partial_patch_raise_mode_aborts_before_mutating(clean_patcher, monkeypatch):
    class _BrokenScrollbarEngine(_FakeDrawEngine):
        def draw_rounded_scrollbar(self, width: Any, height: Any, totally_renamed: Any) -> bool:
            return False

    fake_canvas_cls = type("CTkCanvas", (_FakeCanvas,), {})
    fake_engine_cls = type("DrawEngine", (_BrokenScrollbarEngine,), {})
    orig_rect = fake_engine_cls.draw_rounded_rect_with_border

    monkeypatch.setattr(
        patcher_mod,
        "probe_compatibility",
        lambda: compat_mod.probe_compatibility(
            loader=lambda: ("6.5.0", fake_canvas_cls, fake_engine_cls)
        ),
    )

    with pytest.raises(IncompatibleCTkError, match="draw_rounded_scrollbar"):
        ctk_boost.patch(on_incompatible="raise")

    assert ctk_boost.is_patched() is False
    assert fake_engine_cls.draw_rounded_rect_with_border is orig_rect


def test_critical_canvas_hook_failure_aborts_cleanly(clean_patcher, monkeypatch):
    class _BrokenCanvas:
        # Missing itemconfig
        def itemconfigure(self, tagOrId: Any, cnf: Any = None, **kw: Any) -> Any:
            return None

        def configure(self, cnf: Any = None, **kw: Any) -> Any:
            return None

        def config(self, cnf: Any = None, **kw: Any) -> Any:
            return None

    fake_canvas_cls = type("CTkCanvas", (_BrokenCanvas,), {})
    fake_engine_cls = type("DrawEngine", (_FakeDrawEngine,), {})
    orig_rect = fake_engine_cls.draw_rounded_rect_with_border

    monkeypatch.setattr(
        patcher_mod,
        "probe_compatibility",
        lambda: compat_mod.probe_compatibility(
            loader=lambda: ("6.0.0", fake_canvas_cls, fake_engine_cls)
        ),
    )

    with pytest.warns(RuntimeWarning, match="CTkCanvas.itemconfig"):
        report = ctk_boost.patch()

    assert ctk_boost.is_patched() is False
    assert report.critical_ok is False
    assert report.can_patch is False
    assert report.patched_hooks == ()
    assert fake_engine_cls.draw_rounded_rect_with_border is orig_rect


def test_runtime_contract_error_warns_once_and_falls_back(clean_patcher, monkeypatch):
    fake_canvas_cls = type("CTkCanvas", (_FakeCanvas,), {})
    fake_engine_cls = type("DrawEngine", (_FakeDrawEngine,), {})

    monkeypatch.setattr(
        patcher_mod,
        "probe_compatibility",
        lambda: compat_mod.probe_compatibility(
            loader=lambda: ("6.0.0", fake_canvas_cls, fake_engine_cls)
        ),
    )

    ctk_boost.patch(on_incompatible="silent")

    # Engine instance missing `_canvas` and `_round_width_to_even_numbers`
    broken_self = fake_engine_cls()

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert fake_engine_cls.draw_rounded_rect_with_border(broken_self, 100, 40, 8, 2) is True
        assert fake_engine_cls.draw_rounded_rect_with_border(broken_self, 100, 40, 8, 2) is True

    runtime_warnings = [w for w in caught if "runtime fallback" in str(w.message)]
    assert len(runtime_warnings) == 1


def test_invalid_policy_raises_value_error(clean_patcher):
    with pytest.raises(ValueError, match="Invalid on_incompatible policy"):
        ctk_boost.patch(on_incompatible="invalid")  # type: ignore[arg-type]
