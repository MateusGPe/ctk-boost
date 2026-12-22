#!/usr/bin/env python3
"""Deterministic resize latency, throughput, and memory-churn benchmark suite.

Compares unpatched CustomTkinter (Tk Canvas backend) against ctk-boost (Blend2D
backend) under headless X11 (`xvfb-run`). Each (backend, scenario) runs in its
own isolated OS process for accurate Peak RSS (VmHWM) and tracemalloc metrics.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gc
import importlib.util
import json
import math
import os
import platform
import resource
import statistics
import subprocess
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any

try:
    import psutil  # type: ignore[import-not-found]
except ImportError:
    psutil = None

REPO_ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = Path(__file__).resolve().parent / "results"

SCENARIOS_DEFAULT = [
    "micro_jitter",
    "macro_snap",
    "dense_tree_50",
    "dense_tree_200",
    "dense_tree_500",
    "burst_unthrottled",
    "burst_debounced",
]


def _load_extension_override(extension_path: str | None) -> str | None:
    """If provided, load `_ctk_boost` from a specific shared object before importing ctk_boost."""
    if not extension_path:
        return None
    ext_file = Path(extension_path).resolve()
    if not ext_file.is_file():
        raise FileNotFoundError(f"Extension module not found: {ext_file}")
    # Ensure repo python/ package is importable
    py_dir = str(REPO_ROOT / "python")
    if py_dir not in sys.path:
        sys.path.insert(0, py_dir)
    spec = importlib.util.spec_from_file_location("ctk_boost._ctk_boost", str(ext_file))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to create module spec for {ext_file}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ctk_boost._ctk_boost"] = mod
    spec.loader.exec_module(mod)
    return str(ext_file)


def _read_vmhwm_kb() -> int:
    """Read Peak RSS (VmHWM) in KiB from /proc/self/status, falling back to getrusage."""
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1])
    except OSError:
        pass
    ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # On Linux ru_maxrss is in KiB; on macOS it is in bytes.
    return int(ru if sys.platform.startswith("linux") else ru // 1024)


def _current_rss_kb() -> int | None:
    if psutil is not None:
        return int(psutil.Process().memory_info().rss // 1024)
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except OSError:
        pass
    return None


def _percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def _latency_summary(samples_ms: list[float]) -> dict[str, float]:
    s = sorted(samples_ms)
    p50 = _percentile(s, 50.0)
    p95 = _percentile(s, 95.0)
    p99 = _percentile(s, 99.0)
    return {
        "count": len(s),
        "min_ms": round(s[0], 4) if s else 0.0,
        "mean_ms": round(statistics.fmean(s), 4) if s else 0.0,
        "p50_ms": round(p50, 4),
        "p95_ms": round(p95, 4),
        "p99_ms": round(p99, 4),
        "max_ms": round(s[-1], 4) if s else 0.0,
        "total_ms": round(sum(s), 4),
        "fps_p50": round(1000.0 / p50, 2) if p50 > 0 else 0.0,
        "fps_p99": round(1000.0 / p99, 2) if p99 > 0 else 0.0,
    }


def _apply_resize(root: Any, w: int, h: int, flush: bool = True) -> None:
    root.geometry(f"{w}x{h}+0+0")
    if flush:
        root.update_idletasks()


def _verify_geometry(root: Any, main_frame: Any, target_w: int, target_h: int, use_boost: bool) -> dict[str, Any]:
    root.update_idletasks()
    actual_w = int(root.winfo_width())
    actual_h = int(root.winfo_height())
    fb_w: int | None = None
    fb_h: int | None = None
    expected_fb_w: int | None = None
    expected_fb_h: int | None = None
    if main_frame is not None:
        canvas = getattr(main_frame, "_canvas", None)
        if canvas is not None:
            cw = int(canvas.winfo_width())
            ch = int(canvas.winfo_height())
            draw_engine = getattr(main_frame, "_draw_engine", None)
            if draw_engine is not None and getattr(draw_engine, "_round_width_to_even_numbers", False):
                cw = (cw // 2) * 2
            if draw_engine is not None and getattr(draw_engine, "_round_height_to_even_numbers", False):
                ch = (ch // 2) * 2
            expected_fb_w = cw
            expected_fb_h = ch
            if use_boost:
                try:
                    from ctk_boost.bridge import get_state

                    st = get_state(canvas)
                    if st is not None:
                        fb_w = int(st.renderer.width)
                        fb_h = int(st.renderer.height)
                except Exception:
                    pass
    root_ok = (actual_w == target_w and actual_h == target_h)
    fb_ok = (fb_w is None or (fb_w == expected_fb_w and fb_h == expected_fb_h))
    return {
        "target_w": target_w,
        "target_h": target_h,
        "actual_w": actual_w,
        "actual_h": actual_h,
        "expected_fb_w": expected_fb_w,
        "expected_fb_h": expected_fb_h,
        "fb_w": fb_w,
        "fb_h": fb_h,
        "ok": bool(root_ok and fb_ok),
    }


def _build_single_frame_ui(ctk: Any, w: int, h: int) -> tuple[Any, Any]:
    root = ctk.CTk()
    root.title("ctk-boost resize bench")
    root.geometry(f"{w}x{h}+0+0")
    root.grid_rowconfigure(0, weight=1)
    root.grid_columnconfigure(0, weight=1)

    frame = ctk.CTkFrame(root, corner_radius=12, border_width=2, border_color="#3b8ed0", fg_color="#242424")
    frame.grid(row=0, column=0, sticky="nsew")
    root.update()
    return root, frame


def _build_dense_tree_ui(ctk: Any, widget_count: int, w: int = 1024, h: int = 768) -> tuple[Any, Any]:
    root = ctk.CTk()
    root.title(f"ctk-boost dense {widget_count}")
    root.geometry(f"{w}x{h}+0+0")
    root.grid_rowconfigure(0, weight=1)
    root.grid_columnconfigure(0, weight=1)

    outer = ctk.CTkFrame(root, corner_radius=10, border_width=2, border_color="#3b8ed0")
    outer.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
    outer.grid_rowconfigure(0, weight=1)
    outer.grid_columnconfigure(0, weight=1)

    scroll = ctk.CTkScrollableFrame(outer, corner_radius=8, border_width=1)
    scroll.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
    cols = 4
    for c in range(cols):
        scroll.grid_columnconfigure(c, weight=1)

    # Reserve outer + scroll + 2 nested section frames
    created = 2
    sub_frames = []
    for s in range(2):
        sf = ctk.CTkFrame(scroll, corner_radius=8, border_width=1, border_color="#444444")
        sf.grid(row=0, column=s * 2, columnspan=2, sticky="ew", padx=4, pady=4)
        sf.grid_columnconfigure(0, weight=1)
        sf.grid_columnconfigure(1, weight=1)
        sub_frames.append(sf)
        created += 1

    idx = 0
    while created < widget_count:
        row = (idx // cols) + 1
        col = idx % cols
        parent = scroll if idx >= 8 else sub_frames[idx % 2]
        prow = row if parent is scroll else (idx // 2) % 4
        pcol = col if parent is scroll else idx % 2
        kind = idx % 4
        if kind == 0:
            wgt = ctk.CTkButton(parent, text=f"Btn {idx}", corner_radius=8, border_width=1, height=28)
        elif kind == 1:
            wgt = ctk.CTkEntry(parent, placeholder_text=f"Entry {idx}", corner_radius=6, border_width=1, height=28)
        elif kind == 2:
            wgt = ctk.CTkSlider(parent, from_=0, to=100, height=18)
            wgt.set((idx * 17) % 100)
        else:
            wgt = ctk.CTkProgressBar(parent, height=14, corner_radius=6)
            wgt.set(((idx * 13) % 100) / 100.0)
        wgt.grid(row=prow, column=pcol, sticky="ew", padx=3, pady=3)
        created += 1
        idx += 1

    root.update()
    return root, outer


def _run_scenario_worker(args: argparse.Namespace) -> dict[str, Any]:
    loaded_ext = _load_extension_override(args.extension_path)
    import customtkinter as ctk

    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")

    use_boost = args.backend == "ctk_boost"
    bridge_mod = None
    if use_boost:
        import ctk_boost
        from ctk_boost import bridge as bridge_mod

        ctk_boost.patch(on_incompatible="warn")
        bridge_mod.set_profiling_enabled(True)
        bridge_mod.reset_profile_stats()

    scenario = args.scenario
    warmup = args.warmup
    scale = args.scale

    def scaled(n: int, minimum: int = 1) -> int:
        return max(minimum, int(round(n * scale)))

    main_frame = None
    target_w, target_h = 800, 600
    extra: dict[str, Any] = {}

    if scenario == "micro_jitter":
        frames = args.iterations if args.iterations is not None else scaled(500)
        root, main_frame = _build_single_frame_ui(ctk, 800, 600)
        sizes = [(800 + i + 1, 600 + i + 1) for i in range(frames)]
        warmup_sizes = [(800 + (i % 2), 600 + (i % 2)) for i in range(warmup)]
        # Reset start geometry after warmup
        target_w, target_h = sizes[-1]

    elif scenario == "macro_snap":
        iters = args.iterations if args.iterations is not None else scaled(100)
        root, main_frame = _build_single_frame_ui(ctk, 400, 300)
        cycle = [(400, 300), (1280, 720), (3840, 2160)]
        sizes = [cycle[i % len(cycle)] for i in range(iters)]
        warmup_sizes = [cycle[i % len(cycle)] for i in range(min(warmup, 9))]
        target_w, target_h = sizes[-1]

    elif scenario.startswith("dense_tree_"):
        widget_count = int(scenario.split("_")[-1])
        frames = args.iterations if args.iterations is not None else scaled(60)
        root, main_frame = _build_dense_tree_ui(ctk, widget_count, 960, 640)
        sizes = [
            (960 + ((i % 20) - 10) * 12, 640 + ((i % 16) - 8) * 10)
            for i in range(frames)
        ]
        warmup_sizes = [(960 + (i % 2) * 8, 640 + (i % 2) * 8) for i in range(min(warmup, 10))]
        target_w, target_h = sizes[-1]
        extra["widget_count"] = widget_count

    elif scenario in ("burst_unthrottled", "burst_debounced"):
        frames = args.iterations if args.iterations is not None else scaled(200)
        root, main_frame = _build_single_frame_ui(ctk, 800, 600)
        sizes = [(800 + (i % 50) * 4, 600 + (i % 50) * 3) for i in range(frames)]
        warmup_sizes = [(800 + (i % 2) * 4, 600 + (i % 2) * 4) for i in range(warmup)]
        target_w, target_h = sizes[-1]
    else:
        raise ValueError(f"Unknown scenario: {scenario}")

    # Warm-up (excluded from timed stats)
    for ww, wh in warmup_sizes:
        _apply_resize(root, ww, wh, flush=True)
    root.update()

    # Count <Configure> events observed during the timed loop
    configure_events = 0

    def _on_configure(_event: Any) -> None:
        nonlocal configure_events
        configure_events += 1

    root.bind("<Configure>", _on_configure, add="+")

    gc.collect()
    gc.disable()
    tracemalloc.start()
    tracemalloc.reset_peak()

    if bridge_mod is not None:
        bridge_mod.reset_profile_stats()

    samples_ms: list[float] = []
    t_wall_start = time.perf_counter_ns()

    if scenario == "burst_unthrottled":
        for w, h in sizes:
            t0 = time.perf_counter_ns()
            _apply_resize(root, w, h, flush=True)
            samples_ms.append((time.perf_counter_ns() - t0) / 1e6)
    elif scenario == "burst_debounced":
        # Fire back-to-back resize requests without per-event update_idletasks(),
        # then coalesce with a single flush at the end.
        for w, h in sizes:
            t0 = time.perf_counter_ns()
            _apply_resize(root, w, h, flush=False)
            samples_ms.append((time.perf_counter_ns() - t0) / 1e6)
        t_flush0 = time.perf_counter_ns()
        root.update_idletasks()
        root.update()
        flush_ms = (time.perf_counter_ns() - t_flush0) / 1e6
        extra["coalesced_flush_ms"] = round(flush_ms, 4)
    else:
        for w, h in sizes:
            t0 = time.perf_counter_ns()
            _apply_resize(root, w, h, flush=True)
            samples_ms.append((time.perf_counter_ns() - t0) / 1e6)

    total_wall_ms = (time.perf_counter_ns() - t_wall_start) / 1e6
    _, py_peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    t_gc0 = time.perf_counter_ns()
    gc.enable()
    gc.collect()
    gc_collect_ms = (time.perf_counter_ns() - t_gc0) / 1e6

    prof_stats = bridge_mod.get_profile_stats() if bridge_mod is not None else {}
    geom_check = _verify_geometry(root, main_frame, target_w, target_h, use_boost)

    peak_rss_kb = _read_vmhwm_kb()
    end_rss_kb = _current_rss_kb()

    # Phase breakdown (ms)
    t_raster_ms = prof_stats.get("native_total_raster_ns", 0) / 1e6
    t_blit_ms = prof_stats.get("native_total_blit_ns", 0) / 1e6
    photo_create_ms = prof_stats.get("photo_create_ns", 0) / 1e6
    py_raster_ms = prof_stats.get("py_raster_call_ns", 0) / 1e6
    py_blit_ms = prof_stats.get("py_blit_call_ns", 0) / 1e6
    t_layout_ms = max(0.0, total_wall_ms - (py_raster_ms + py_blit_ms + photo_create_ms))

    extra["configure_events"] = configure_events
    extra["dropped_or_coalesced_frames"] = max(0, len(sizes) - configure_events)

    try:
        root.destroy()
    except Exception:
        pass
    if use_boost:
        import ctk_boost

        ctk_boost.unpatch()

    return {
        "backend": args.backend,
        "scenario": scenario,
        "extension_override": loaded_ext,
        "latency": _latency_summary(samples_ms),
        "total_wall_ms": round(total_wall_ms, 4),
        "gc_collect_ms": round(gc_collect_ms, 4),
        "phases_ms": {
            "t_layout": round(t_layout_ms, 4),
            "t_raster": round(t_raster_ms, 4),
            "t_blit": round(t_blit_ms, 4),
            "photo_create": round(photo_create_ms, 4),
        },
        "churn": {
            "native_render_count": prof_stats.get("native_render_count", 0),
            "native_realloc_count": prof_stats.get("native_realloc_count", 0),
            "photo_realloc_count": prof_stats.get("photo_realloc_count", 0),
            "py_render_calls": prof_stats.get("py_render_calls", 0),
            "py_cache_hits": prof_stats.get("py_cache_hits", 0),
        },
        "memory": {
            "peak_rss_kb": peak_rss_kb,
            "end_rss_kb": end_rss_kb,
            "py_tracemalloc_peak_kb": round(py_peak_bytes / 1024.0, 2),
        },
        "geometry_check": geom_check,
        "extra": extra,
    }


def _run_child(
    backend: str,
    scenario: str,
    warmup: int,
    scale: float,
    iterations: int | None,
    extension_path: str | None,
) -> dict[str, Any]:
    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--worker",
        "--backend",
        backend,
        "--scenario",
        scenario,
        "--warmup",
        str(warmup),
        "--scale",
        str(scale),
    ]
    if iterations is not None:
        cmd.extend(["--iterations", str(iterations)])
    if extension_path:
        cmd.extend(["--extension-path", extension_path])

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Worker failed ({backend}/{scenario}, exit={proc.returncode}):\n"
            f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
        )
    # Parse the last non-empty JSON line from stdout (guards against Tk warnings)
    for line in reversed(proc.stdout.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)
    raise RuntimeError(f"Worker produced no JSON output ({backend}/{scenario}):\n{proc.stdout}")


def _fmt_speedup(base: float, boost: float) -> str:
    if base <= 0 or boost <= 0:
        return "n/a"
    return f"{base / boost:.2f}x"


def _print_markdown_report(results: dict[str, dict[str, Any]]) -> None:
    print("\n## Resize Benchmark Comparison: Baseline (Tk) vs ctk-boost (Blend2D)\n")
    headers = [
        "Scenario",
        "Base p50 (ms)",
        "Boost p50 (ms)",
        "p50 Speedup",
        "Base p99 (ms)",
        "Boost p99 (ms)",
        "p99 Speedup",
        "Base RSS (MB)",
        "Boost RSS (MB)",
        "RSS Ratio",
        "t_layout (ms)",
        "t_raster (ms)",
        "t_blit (ms)",
        "Reallocs (BL/Photo)",
        "Geom OK",
    ]
    print("| " + " | ".join(headers) + " |")
    print("| " + " | ".join(["---"] * len(headers)) + " |")

    for scenario, pair in results.items():
        b = pair.get("baseline")
        c = pair.get("ctk_boost")
        if not b or not c:
            continue
        b_p50 = b["latency"]["p50_ms"]
        c_p50 = c["latency"]["p50_ms"]
        b_p99 = b["latency"]["p99_ms"]
        c_p99 = c["latency"]["p99_ms"]
        b_rss = b["memory"]["peak_rss_kb"] / 1024.0
        c_rss = c["memory"]["peak_rss_kb"] / 1024.0
        ph = c["phases_ms"]
        ch = c["churn"]
        ok = "YES" if (b["geometry_check"]["ok"] and c["geometry_check"]["ok"]) else "NO"
        row = [
            scenario,
            f"{b_p50:.3f}",
            f"{c_p50:.3f}",
            _fmt_speedup(b_p50, c_p50),
            f"{b_p99:.3f}",
            f"{c_p99:.3f}",
            _fmt_speedup(b_p99, c_p99),
            f"{b_rss:.1f}",
            f"{c_rss:.1f}",
            _fmt_speedup(b_rss, c_rss),
            f"{ph['t_layout']:.1f}",
            f"{ph['t_raster']:.1f}",
            f"{ph['t_blit']:.1f}",
            f"{ch['native_realloc_count']}/{ch['photo_realloc_count']}",
            ok,
        ]
        print("| " + " | ".join(row) + " |")
    print()


def _check_baseline(
    baseline_path: Path,
    current_results: dict[str, dict[str, Any]],
    max_regression_pct: float,
) -> list[str]:
    with open(baseline_path, "r", encoding="utf-8") as fh:
        baseline_doc = json.load(fh)
    base_scenarios = baseline_doc.get("results", {})
    failures: list[str] = []
    for scenario, pair in current_results.items():
        if scenario not in base_scenarios:
            continue
        cur_boost = pair.get("ctk_boost")
        base_boost = base_scenarios[scenario].get("ctk_boost")
        if not cur_boost or not base_boost:
            continue
        cur_p95 = float(cur_boost["latency"]["p95_ms"])
        base_p95 = float(base_boost["latency"]["p95_ms"])
        if base_p95 <= 0:
            continue
        pct_change = ((cur_p95 - base_p95) / base_p95) * 100.0
        if pct_change > max_regression_pct:
            failures.append(
                f"{scenario}: p95 regressed +{pct_change:.1f}% ({base_p95:.3f} ms -> {cur_p95:.3f} ms, "
                f"limit +{max_regression_pct:.1f}%)"
            )
    return failures


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ctk-boost resize profiling & benchmark suite")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--backend", choices=["baseline", "ctk_boost"], help=argparse.SUPPRESS)
    parser.add_argument("--scenario", help=argparse.SUPPRESS)

    parser.add_argument(
        "--scenarios",
        nargs="+",
        default=SCENARIOS_DEFAULT,
        choices=SCENARIOS_DEFAULT,
        help="Subset of scenarios to execute.",
    )
    parser.add_argument("--warmup", type=int, default=20, help="Warm-up resizes excluded from stats.")
    parser.add_argument(
        "--scale",
        type=float,
        default=1.0,
        help="Multiply default iteration counts (e.g. 0.1 for quick smoke test).",
    )
    parser.add_argument(
        "--iterations",
        type=int,
        default=None,
        help="Override iteration count for every selected scenario.",
    )
    parser.add_argument(
        "--extension-path",
        type=str,
        default=None,
        help="Path to a specific _ctk_boost*.so (e.g. build-profile/_ctk_boost*.so).",
    )
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        help="Explicit JSON output path (defaults to benchmarks/results/resize_bench_<timestamp>.json).",
    )
    parser.add_argument(
        "--check-baseline",
        type=str,
        default=None,
        help="Compare ctk-boost p95 latencies against a baseline JSON; exit non-zero on regression.",
    )
    parser.add_argument(
        "--max-regression-pct",
        type=float,
        default=10.0,
        help="Maximum allowed p95 latency regression percentage for --check-baseline.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.worker:
        result = _run_scenario_worker(args)
        print(json.dumps(result))
        return 0

    timestamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = Path(args.output) if args.output else (RESULTS_DIR / f"resize_bench_{timestamp}.json")

    results: dict[str, dict[str, Any]] = {}
    for scenario in args.scenarios:
        print(f"[bench] Running scenario: {scenario} ...", file=sys.stderr, flush=True)
        pair: dict[str, Any] = {}
        for backend in ("baseline", "ctk_boost"):
            pair[backend] = _run_child(
                backend=backend,
                scenario=scenario,
                warmup=args.warmup,
                scale=args.scale,
                iterations=args.iterations,
                extension_path=args.extension_path if backend == "ctk_boost" else None,
            )
        results[scenario] = pair

    payload = {
        "timestamp": timestamp,
        "environment": {
            "python": sys.version,
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "display": os.environ.get("DISPLAY"),
            "psutil_available": psutil is not None,
            "extension_path": args.extension_path,
            "warmup": args.warmup,
            "scale": args.scale,
            "iterations_override": args.iterations,
        },
        "results": results,
    }

    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)

    _print_markdown_report(results)
    print(f"Saved JSON report: {out_path}")

    if args.check_baseline:
        failures = _check_baseline(Path(args.check_baseline), results, args.max_regression_pct)
        if failures:
            print("\nREGRESSION GUARD FAILED:", file=sys.stderr)
            for msg in failures:
                print(f"  - {msg}", file=sys.stderr)
            return 1
        print(f"Regression guard passed (max allowed p95 regression: +{args.max_regression_pct:.1f}%).")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
