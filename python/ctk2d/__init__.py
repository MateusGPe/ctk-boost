"""ctk2d: High-performance Blend2D rendering backend for CustomTkinter."""

from .patcher import is_patched, patch, unpatch

__all__ = ["patch", "unpatch", "is_patched"]
__version__ = "0.1.0"
