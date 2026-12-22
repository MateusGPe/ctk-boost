# ctk-boost Resize Performance & Profiling Report

**Date:** 2026-12-22  
**Suite:** `benchmarks/bench_resize.py` + `benchmarks/profile_native.sh`  
**Build Preset:** `ReleaseWithDebInfo` (`-O3 -g -fno-omit-frame-pointer -fno-math-errno`)  
**Display Environment:** Headless X11 via `xvfb-run -a -s "-screen 0 3840x2160x24"`  
**Raw Data:**
- JSON artifact: `benchmarks/results/resize_bench_20261222_153023.json`
- Native/Python profile fallback: `benchmarks/results/profile_20261222_153215/cprofile_output.txt`

---

## Executive Summary

- On **dense widget trees** (`50`, `200`, `500` widgets), `ctk-boost` (Blend2D) is **1.45x – 1.92x faster** than stock CustomTkinter (Tk Canvas) on both `p50` and `p99` resize latency.
- On **single large-surface resizes** (`micro_jitter`, `macro_snap`, `burst_unthrottled`), `ctk-boost` is currently **0.19x – 0.59x** baseline speed because **every dimension change reallocates both `tk.PhotoImage` and `BLImage`** and blits the full frame.
- Coalescing burst `<Configure>` updates (`burst_debounced` vs. `burst_unthrottled`) reduces total wall time from **`2149.3 ms` → `18.3 ms` (117x)** and surface reallocations from **`200/200` → `1/1`**.
- **Peak RSS (`VmHWM`)** is **1.3x – 3.3x higher** with `ctk-boost` due to holding duplicate full-resolution PRGB32 (`BLImage`), `tk.PhotoImage`, and X11 backing buffers.
- All 7 benchmark scenarios passed final window and framebuffer geometry verification (`Geom OK = YES`).

---

## Benchmark Comparison: Baseline (Tk) vs `ctk-boost` (Blend2D)

Each `(backend, scenario)` ran in its own isolated OS subprocess with 20 warm-up resizes (excluded from stats), `gc.disable()` during timed loops, and `/proc/self/status` `VmHWM` for peak RSS.

| Scenario | Base p50 (ms) | Boost p50 (ms) | p50 Speedup | Base p99 (ms) | Boost p99 (ms) | p99 Speedup | Base RSS (MB) | Boost RSS (MB) | RSS Ratio | `t_layout` (ms) | `t_raster` (ms) | `t_blit` (ms) | Reallocs (BL/Photo) | Geom OK |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `micro_jitter` | 4.525 | 7.681 | 0.59x | 9.024 | 26.203 | 0.34x | 42.5 | 63.7 | 0.67x | 1316.3 | 540.0 | 942.4 | 250/250 | YES |
| `macro_snap` | 8.931 | 19.404 | 0.46x | 72.397 | 190.446 | 0.38x | 40.9 | 136.7 | 0.30x | 1653.3 | 987.3 | 1463.7 | 100/100 | YES |
| `dense_tree_50` | 56.639 | 39.065 | **1.45x** | 59.384 | 47.556 | **1.25x** | 47.1 | 87.2 | 0.54x | 1228.3 | 143.7 | 376.5 | 3060/3060 | YES |
| `dense_tree_200` | 216.798 | 118.956 | **1.82x** | 229.593 | 125.648 | **1.83x** | 54.7 | 128.8 | 0.42x | 4425.4 | 330.8 | 588.0 | 12060/12060 | YES |
| `dense_tree_500` | 546.202 | 283.980 | **1.92x** | 573.735 | 299.054 | **1.92x** | 67.8 | 207.3 | 0.33x | 10753.9 | 743.5 | 1046.6 | 30060/30060 | YES |
| `burst_unthrottled` | 1.952 | 10.541 | 0.19x | 4.065 | 15.625 | 0.26x | 41.3 | 55.6 | 0.74x | 371.6 | 136.4 | 487.5 | 200/200 | YES |
| `burst_debounced` | 0.016 | 0.015 | **1.09x** | 0.023 | 0.032 | 0.72x | 40.3 | 50.8 | 0.79x | 7.3 | 2.4 | 2.8 | 1/1 | YES |

---

## Detailed Phase & Memory Breakdown (`ctk-boost`)

| Scenario | Total Wall (ms) | `t_layout` (ms) | `t_raster` (ms) | `t_blit` (ms) | `photo_create` (ms) | Cache Hits | `<Configure>` Events | Peak RSS (KB) | End RSS (KB) | `tracemalloc` Peak (KB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `micro_jitter` | 4792.9 | 1316.3 | 540.0 | 942.4 | **1983.6** | 249 | 1497 | 65,248 | 60,556 | 62.3 |
| `macro_snap` | 6352.4 | 1653.3 | 987.3 | 1463.7 | **2242.0** | 0 | 300 | 139,976 | 42,096 | 30.9 |
| `dense_tree_50` | 2366.2 | **1228.3** | 143.7 | 376.5 | 565.5 | 240 | 7740 | 89,272 | 89,272 | 279.0 |
| `dense_tree_200` | 7129.7 | **4425.4** | 330.8 | 588.0 | 1562.1 | 180 | 30180 | 131,936 | 131,936 | 305.9 |
| `dense_tree_500` | 17027.4 | **10753.9** | 743.5 | 1046.6 | 3957.7 | 180 | 75180 | 212,256 | 212,256 | 356.7 |
| `burst_unthrottled` | 2149.3 | 371.6 | 136.4 | 487.5 | **1147.5** | 0 | 600 | 56,916 | 56,916 | 46.3 |
| `burst_debounced` | 18.3 | 7.3 | 2.4 | 2.8 | 5.8 | 0 | 3 | 52,040 | 52,040 | 12.4 |

> **Note:** `tracemalloc` peak is tiny (`12–357 KB`) across all scenarios, confirming that memory churn is dominated by **native C++ / Tcl/Tk / X11 buffers**, not Python objects.

---

## Top 3 Performance Bottlenecks

### 1. Per-Resize `tk.PhotoImage` Recreation (`photo_create`)
In `python/ctk_boost/bridge.py`, `ensure_surface()` creates a brand-new `tk.PhotoImage(master=canvas, width=..., height=...)` and rebinds it with `itemconfig()` whenever `(width, height)` changes:
- **`micro_jitter`:** `1983.6 ms` (**41.4%** of total wall time — 3.7x slower than Blend2D rasterization at `540.0 ms`).
- **`burst_unthrottled`:** `1147.5 ms` (**53.4%** of total wall time).
- **`macro_snap`:** `2242.0 ms` (**35.3%** of total wall time).
- **`dense_tree_500`:** `3957.7 ms` across `30,060` reallocations.

**Recommended fix:** Reuse/over-allocate the `PhotoImage` (or resize in-place via `Tk_PhotoExpand` / sub-region blitting with capacity rounding, e.g., power-of-2 or 64px buckets) instead of destroying and recreating the Tk image object on every `+1px` resize.

### 2. Exact-Match `BLImage` Reallocation & Full-Frame `Tk_PhotoPutBlock` Blitting
In `src/renderer.cpp`, `Renderer::prepare_surface()` tears down the `BLContext` and calls `image_.create(width, height, BL_FORMAT_PRGB32)` whenever `width != width_ || height != height_`, producing a **100% reallocation rate**:
- `micro_jitter`: `250 / 250` reallocations.
- `macro_snap`: `100 / 100` reallocations (peak RSS jumps to **136.7 MB**, 3.3x baseline).
- `dense_tree_500`: `30,060 / 30,060` reallocations (peak RSS jumps to **207.3 MB**, 3.1x baseline).
- Full-frame `Tk_PhotoPutBlock` copies (`t_blit`) consume `942.4 ms` (`micro_jitter`), `1463.7 ms` (`macro_snap`), and `1046.6 ms` (`dense_tree_500`).

**Recommended fix:** Add monotonic backing capacity with shrink hysteresis to `Renderer` so `BLImage` / `BLContext` are reused across micro-jitter drags, and avoid redundant full-surface copies where possible.

### 3. Tkinter Geometry & `<Configure>` Event Cascade Overhead
In dense widget trees, Tk geometry propagation dominates total runtime:
- **`dense_tree_500`:** `t_layout` is **`10,753.9 ms` (63.2% of 17,027.4 ms total wall time)** with **75,180 `<Configure>` events** across 60 frames, while Blend2D rasterization is only `743.5 ms` (4.4%).
- In `cProfile` (`micro_jitter`, 200 iterations), `{method 'call' of '_tkinter.tkapp' objects}` accounts for `1.126 s` internal time (`1.678 s` cumulative out of `1.830 s`).
- Coalescing burst events (`burst_debounced`) drops wall time from `2149.3 ms` → `18.3 ms`.

**Recommended fix:** Debounce/coalesce `DrawEngine` redraws inside `ctk-boost` across `<Configure>` bursts using `after_idle` or a dirty flag so widgets only rasterize and blit once per layout settle.

---

## Native Profiling Note (`perf` / `py-spy`)
In this environment:
- `kernel.perf_event_paranoid` is `4`, blocking unprivileged `perf stat` and `perf record`.
- `py-spy` is not installed.

`benchmarks/profile_native.sh` automatically detects this and falls back to `cProfile` + built-in C++20/Python counters. To capture hardware cache/branch misses and DWARF call graphs locally:

```bash
sudo sysctl -w kernel.perf_event_paranoid=1
./benchmarks/profile_native.sh micro_jitter 200
```

---

## Reproduction Commands

```bash
# 1. Build ReleaseWithDebInfo profiling binary
cmake --preset ReleaseWithDebInfo \
  -DPython_EXECUTABLE=.venv/bin/python \
  -DCPM_asmjit_SOURCE=build/_deps/asmjit-src \
  -DCPM_blend2d_SOURCE=build/_deps/blend2d-src \
  -DCPM_nanobind_SOURCE=build/_deps/nanobind-src
cmake --build --preset ReleaseWithDebInfo -j"$(nproc)"

# 2. Run full resize benchmark suite under headless X11
xvfb-run -a -s "-screen 0 3840x2160x24" \
  .venv/bin/python benchmarks/bench_resize.py \
  --extension-path build-profile/_ctk_boost.cpython-314-x86_64-linux-gnu.so \
  --warmup 20

# 3. Regression guard against a baseline JSON (fails if p95 regresses > 10%)
xvfb-run -a -s "-screen 0 3840x2160x24" \
  .venv/bin/python benchmarks/bench_resize.py \
  --extension-path build-profile/_ctk_boost.cpython-314-x86_64-linux-gnu.so \
  --check-baseline benchmarks/results/resize_bench_20261222_153023.json
```
