# ctk-boost

High-performance C++20 SDF 9-slice rendering backend that monkey-patches [CustomTkinter](https://github.com/TomSchimansky/CustomTkinter).

`ctk-boost` replaces CustomTkinter's canvas polygon/shape drawing routines with a native C++20 signed-distance-field (SDF) rasterizer connected directly to Tcl/Tk via `nanobind` and Tcl/Tk stubs, with zero external rendering dependencies.

## Features

- **Pure C++20 SDF 9-slice rasterizer** — anti-aliased rounded rectangles, borders, progress bars, sliders, scrollbars, split rects, and corner masks with no Blend2D/AsmJit dependency.
- **Reversible & idempotent patching** — call `ctk_boost.patch()` to enable and `ctk_boost.unpatch()` to restore stock CustomTkinter behavior at runtime.
- **Compatibility probing** — inspects CustomTkinter's version and method contracts before patching (`ctk_boost.check_compatibility()`), with configurable `on_incompatible` policy (`"warn"`, `"raise"`, or `"silent"`).
- **Minimal footprint** — no mandatory runtime Python dependencies; install `customtkinter` alongside it.

## Installation

```bash
pip install ctk-boost customtkinter
```

Prebuilt wheels target CPython 3.10–3.14 on Linux (`x86_64`, `aarch64`), macOS (`arm64`, `x86_64`), and Windows (`AMD64`).

## Quick Start

```python
import customtkinter as ctk
import ctk_boost

# Patch CustomTkinter before creating widgets
report = ctk_boost.patch()
# Or fail loudly on incompatible CustomTkinter versions:
# report = ctk_boost.patch(on_incompatible="raise")

app = ctk.CTk()
app.geometry("400x200")

btn = ctk.CTkButton(app, text="Hello, ctk-boost!")
btn.pack(padx=20, pady=40)

app.mainloop()
```

### Checking Compatibility & Unpatching

```python
import ctk_boost

report = ctk_boost.check_compatibility()
print(report)

ctk_boost.patch()
assert ctk_boost.is_patched()

ctk_boost.unpatch()
assert not ctk_boost.is_patched()
```

## Compatibility

- **Python**: `>=3.10`
- **CustomTkinter**: tested against `>=5.0.0, <7.0.0` (`TESTED_CTK_MIN_INCLUSIVE` / `TESTED_CTK_MAX_EXCLUSIVE`)

## Building from Source

Building from source requires a C++20 compiler, CMake `>=3.24`, Ninja (or Make), and Tcl/Tk development headers and stub libraries (`tk-dev`/`tcl-dev` on Debian/Ubuntu, `tcl-tk` via Homebrew on macOS).

```bash
git clone https://github.com/MateusGPe/ctk-boost.git
cd ctk-boost
pip install -e ".[dev]"
```

Run the interactive widget showcase:

```bash
python examples/showcase.py
```

Run the Python test suite:

```bash
pytest
```

## License

MIT License — see [LICENSE](LICENSE).
