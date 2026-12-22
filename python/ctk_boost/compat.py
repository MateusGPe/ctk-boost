"""CustomTkinter version & structural contract probing for ctk-boost."""

from __future__ import annotations

import importlib
import inspect
import re
from dataclasses import dataclass, field
from typing import Any, Callable

TESTED_CTK_MIN_INCLUSIVE: tuple[int, int, int] = (5, 0, 0)
TESTED_CTK_MAX_EXCLUSIVE: tuple[int, int, int] = (7, 0, 0)

_VERSION_RE = re.compile(r"^\s*(\d+)(?:\.(\d+))?(?:\.(\d+))?")


@dataclass(frozen=True)
class MethodContract:
    """Expected callable signature contract for a CustomTkinter hook."""

    owner: str  # "CTkCanvas" | "DrawEngine"
    name: str
    required_params: tuple[str, ...]
    optional_params: tuple[str, ...] = ()
    critical: bool = False
    flexible_canvas_args: bool = False

    @property
    def qualified_name(self) -> str:
        return f"{self.owner}.{self.name}"


CANVAS_CONTRACTS: tuple[MethodContract, ...] = (
    MethodContract(
        owner="CTkCanvas",
        name="itemconfig",
        required_params=(),
        optional_params=(),
        critical=True,
        flexible_canvas_args=True,
    ),
    MethodContract(
        owner="CTkCanvas",
        name="itemconfigure",
        required_params=(),
        optional_params=(),
        critical=True,
        flexible_canvas_args=True,
    ),
    MethodContract(
        owner="CTkCanvas",
        name="configure",
        required_params=(),
        optional_params=(),
        critical=True,
        flexible_canvas_args=True,
    ),
    MethodContract(
        owner="CTkCanvas",
        name="config",
        required_params=(),
        optional_params=(),
        critical=True,
        flexible_canvas_args=True,
    ),
)

DRAW_ENGINE_CONTRACTS: tuple[MethodContract, ...] = (
    MethodContract(
        owner="DrawEngine",
        name="draw_background_corners",
        required_params=("width", "height"),
    ),
    MethodContract(
        owner="DrawEngine",
        name="draw_rounded_rect_with_border",
        required_params=("width", "height", "corner_radius", "border_width"),
        optional_params=("overwrite_preferred_drawing_method",),
    ),
    MethodContract(
        owner="DrawEngine",
        name="draw_rounded_progress_bar_with_border",
        required_params=(
            "width",
            "height",
            "corner_radius",
            "border_width",
            "progress_value_1",
            "progress_value_2",
            "orientation",
        ),
    ),
    MethodContract(
        owner="DrawEngine",
        name="draw_rounded_slider_with_border_and_button",
        required_params=(
            "width",
            "height",
            "corner_radius",
            "border_width",
            "button_length",
            "button_corner_radius",
            "slider_value",
            "orientation",
        ),
    ),
    MethodContract(
        owner="DrawEngine",
        name="draw_rounded_scrollbar",
        required_params=(
            "width",
            "height",
            "corner_radius",
            "border_spacing",
            "start_value",
            "end_value",
            "orientation",
        ),
    ),
    MethodContract(
        owner="DrawEngine",
        name="draw_rounded_rect_with_border_vertical_split",
        required_params=(
            "width",
            "height",
            "corner_radius",
            "border_width",
            "left_section_width",
        ),
    ),
)


@dataclass(frozen=True)
class CompatibilityReport:
    """Structured result of probing/patching the installed CustomTkinter."""

    ctk_version: str | None
    in_tested_range: bool
    critical_ok: bool
    compatible_hooks: tuple[str, ...] = ()
    skipped_hooks: dict[str, str] = field(default_factory=dict)
    patched_hooks: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    import_error: str | None = None

    @property
    def is_compatible(self) -> bool:
        """True if CTk imported cleanly, critical hooks pass, and no hook was skipped."""
        return self.import_error is None and self.critical_ok and not self.skipped_hooks

    @property
    def can_patch(self) -> bool:
        """True if CTk imported cleanly, critical hooks pass, and at least one draw hook works."""
        if self.import_error is not None or not self.critical_ok:
            return False
        return any(hook.startswith("DrawEngine.") for hook in self.compatible_hooks)


class IncompatibleCTkError(RuntimeError):
    """Raised by patch(on_incompatible='raise') when CustomTkinter is incompatible."""

    def __init__(self, message: str, report: CompatibilityReport | None = None) -> None:
        super().__init__(message)
        self.report = report


def parse_version_tuple(version_str: str | None) -> tuple[int, int, int] | None:
    """Parse a version string prefix like '6.0.0' or '5.2.2a1' into (major, minor, patch)."""
    if not version_str:
        return None
    match = _VERSION_RE.match(str(version_str))
    if not match:
        return None
    major = int(match.group(1))
    minor = int(match.group(2)) if match.group(2) is not None else 0
    patch = int(match.group(3)) if match.group(3) is not None else 0
    return (major, minor, patch)


def is_version_in_tested_range(version_str: str | None) -> bool:
    """Return True if version_str parses cleanly and falls within the tested range."""
    parsed = parse_version_tuple(version_str)
    if parsed is None:
        return False
    return TESTED_CTK_MIN_INCLUSIVE <= parsed < TESTED_CTK_MAX_EXCLUSIVE


def load_ctk_targets() -> tuple[str | None, Any, Any]:
    """Lazily import customtkinter and return (version, CTkCanvas, DrawEngine)."""
    ctk_mod = importlib.import_module("customtkinter")
    core_rendering = importlib.import_module("customtkinter.windows.widgets.core_rendering")
    ctk_canvas = getattr(core_rendering, "CTkCanvas")
    draw_engine = getattr(core_rendering, "DrawEngine")
    version = getattr(ctk_mod, "__version__", None)
    return (str(version) if version is not None else None, ctk_canvas, draw_engine)


def _check_contract(target_cls: Any, contract: MethodContract) -> str | None:
    """Return None if target_cls satisfies contract, otherwise a human-readable reason."""
    if not hasattr(target_cls, contract.name):
        return f"Missing attribute {contract.qualified_name}"

    attr = getattr(target_cls, contract.name)
    if not callable(attr):
        return f"{contract.qualified_name} is not callable"

    try:
        sig = inspect.signature(attr)
    except (TypeError, ValueError) as exc:
        return f"Could not inspect signature of {contract.qualified_name}: {exc}"

    params = list(sig.parameters.values())
    if not params:
        return f"{contract.qualified_name} has no 'self' parameter"

    # Drop 'self' (first parameter on unbound class method)
    non_self = params[1:]

    if contract.flexible_canvas_args:
        has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in non_self)
        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in non_self)
        if contract.name in ("itemconfig", "itemconfigure"):
            positional_count = sum(
                1
                for p in non_self
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            )
            if positional_count < 1 and not has_varargs:
                return f"{contract.qualified_name} does not accept a tag/id argument"
        if not (has_varkw or has_varargs or len(non_self) >= 1):
            return f"{contract.qualified_name} has unexpected signature {sig}"
        return None

    has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in non_self)
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in non_self)

    positional = [
        p
        for p in non_self
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    provided_count = len(contract.required_params) + len(contract.optional_params)

    # Check that all required arguments can be passed positionally without missing names.
    if not has_varargs:
        if len(positional) < len(contract.required_params):
            return (
                f"{contract.qualified_name} expects {len(positional)} positional args, "
                f"need at least {len(contract.required_params)} ({', '.join(contract.required_params)})"
            )
        actual_names = tuple(p.name for p in positional[: len(contract.required_params)])
        if actual_names != contract.required_params:
            return (
                f"{contract.qualified_name} signature mismatch: "
                f"expected ({', '.join(contract.required_params)}), got ({', '.join(actual_names)})"
            )

    # Ensure there are no extra mandatory parameters beyond what our wrapper supplies.
    required_actual = [
        p
        for p in non_self
        if p.default is inspect.Parameter.empty
        and p.kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        )
    ]
    if len(required_actual) > provided_count:
        extra = [p.name for p in required_actual[provided_count:]]
        return (
            f"{contract.qualified_name} has unexpected required parameter(s): {', '.join(extra)}"
        )

    # Ensure any optional param our wrapper forwards is accepted if present.
    if contract.optional_params and not has_varargs and not has_varkw:
        if len(positional) > len(contract.required_params):
            actual_opt = positional[len(contract.required_params)]
            if actual_opt.name != contract.optional_params[0]:
                return (
                    f"{contract.qualified_name} optional parameter mismatch: "
                    f"expected '{contract.optional_params[0]}', got '{actual_opt.name}'"
                )

    return None


def probe_compatibility(
    loader: Callable[[], tuple[str | None, Any, Any]] = load_ctk_targets,
) -> tuple[CompatibilityReport, Any | None, Any | None]:
    """Probe the installed CustomTkinter and return (report, CTkCanvas, DrawEngine)."""
    try:
        ctk_version, ctk_canvas, draw_engine = loader()
    except Exception as exc:
        msg = f"Failed to import CustomTkinter rendering classes: {exc}"
        report = CompatibilityReport(
            ctk_version=None,
            in_tested_range=False,
            critical_ok=False,
            warnings=(msg,),
            import_error=msg,
        )
        return report, None, None

    in_range = is_version_in_tested_range(ctk_version)
    warnings: list[str] = []
    if not in_range:
        ver_display = ctk_version or "<unknown>"
        min_s = ".".join(str(x) for x in TESTED_CTK_MIN_INCLUSIVE)
        max_s = ".".join(str(x) for x in TESTED_CTK_MAX_EXCLUSIVE)
        warnings.append(
            f"CustomTkinter {ver_display} is outside the tested range >={min_s},<{max_s}; "
            "proceeding with structural contract checks."
        )

    compatible: list[str] = []
    skipped: dict[str, str] = {}
    critical_ok = True

    for contract in CANVAS_CONTRACTS:
        reason = _check_contract(ctk_canvas, contract)
        if reason is None:
            compatible.append(contract.qualified_name)
        else:
            skipped[contract.qualified_name] = reason
            if contract.critical:
                critical_ok = False
            warnings.append(f"Skipping {contract.qualified_name}: {reason}")

    for contract in DRAW_ENGINE_CONTRACTS:
        reason = _check_contract(draw_engine, contract)
        if reason is None:
            compatible.append(contract.qualified_name)
        else:
            skipped[contract.qualified_name] = reason
            warnings.append(f"Skipping {contract.qualified_name}: {reason}")

    report = CompatibilityReport(
        ctk_version=ctk_version,
        in_tested_range=in_range,
        critical_ok=critical_ok,
        compatible_hooks=tuple(compatible),
        skipped_hooks=skipped,
        warnings=tuple(warnings),
    )
    return report, ctk_canvas, draw_engine
