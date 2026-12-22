"""ctk-boost: High-performance C++20 SDF 9-slice rendering backend for CustomTkinter."""

from .compat import (
    CompatibilityReport,
    IncompatibleCTkError,
    TESTED_CTK_MAX_EXCLUSIVE,
    TESTED_CTK_MIN_INCLUSIVE,
)
from .patcher import check_compatibility, is_patched, patch, unpatch

__all__ = [
    "CompatibilityReport",
    "IncompatibleCTkError",
    "TESTED_CTK_MAX_EXCLUSIVE",
    "TESTED_CTK_MIN_INCLUSIVE",
    "check_compatibility",
    "is_patched",
    "patch",
    "unpatch",
]
__version__ = "0.1.0"
