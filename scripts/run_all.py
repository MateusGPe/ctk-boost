#!/usr/bin/env python3
"""Automated script to build ctk_boost and run all C++ tests, Python tests, and fuzzers."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "build"
BUILD_SAN_DIR = ROOT / "build-san"
BUILD_FUZZ_DIR = ROOT / "build-fuzz"
PYTHON_PKG_PREFIX = ROOT / "python"
FUZZ_CORPUS_DIR = ROOT / "tests" / "fuzz" / "corpus"


@dataclass
class StepResult:
    name: str
    passed: bool
    elapsed_s: float
    detail: str = ""


def _cmake_generator_args() -> list[str]:
    if shutil.which("ninja"):
        return ["-G", "Ninja"]
    return []


def _python_test_cmd(*extra_args: str) -> list[str]:
    cmd = [sys.executable, "-m", "pytest", *extra_args]
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
        cmd = ["xvfb-run", "-a", *cmd]
    return cmd


def _run_cmd(cmd: list[str], *, cwd: Path = ROOT, env: dict[str, str] | None = None) -> None:
    print(f"+ {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, cwd=cwd, env=env, check=True)


def _run_step(name: str, fn) -> StepResult:
    print(f"\n=== {name} ===", flush=True)
    t0 = time.monotonic()
    try:
        fn()
    except subprocess.CalledProcessError as exc:
        elapsed = time.monotonic() - t0
        return StepResult(name, False, elapsed, f"exit code {exc.returncode}")
    except RuntimeError as exc:
        elapsed = time.monotonic() - t0
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        return StepResult(name, False, elapsed, str(exc))
    elapsed = time.monotonic() - t0
    return StepResult(name, True, elapsed)


def _find_clangxx() -> str:
    for candidate in ("clang++",):
        path = shutil.which(candidate)
        if path:
            return path
    raise RuntimeError("clang++ not found on PATH (required for libFuzzer).")


def _build_main(build_type: str, build_tests: bool) -> None:
    if not shutil.which("cmake"):
        raise RuntimeError("cmake not found on PATH.")
    configure_cmd = [
        "cmake",
        "-S", str(ROOT),
        "-B", str(BUILD_DIR),
        *_cmake_generator_args(),
        f"-DCMAKE_BUILD_TYPE={build_type}",
        "-DCTK_BOOST_BUILD_PYTHON=ON",
        f"-DCTK_BOOST_BUILD_TESTS={'ON' if build_tests else 'OFF'}",
        "-DCTK_BOOST_BUILD_FUZZ=OFF",
        "-DCTK_BOOST_ENABLE_SANITIZERS=OFF",
    ]
    _run_cmd(configure_cmd)
    _run_cmd(["cmake", "--build", str(BUILD_DIR), "--parallel"])
    _run_cmd(["cmake", "--install", str(BUILD_DIR), "--prefix", str(PYTHON_PKG_PREFIX)])


def _run_cpp_tests(build_dir: Path) -> None:
    if not shutil.which("ctest"):
        raise RuntimeError("ctest not found on PATH.")
    _run_cmd(["ctest", "--test-dir", str(build_dir), "--output-on-failure"])


def _build_and_run_sanitizers() -> None:
    if not shutil.which("cmake"):
        raise RuntimeError("cmake not found on PATH.")
    configure_cmd = [
        "cmake",
        "-S", str(ROOT),
        "-B", str(BUILD_SAN_DIR),
        *_cmake_generator_args(),
        "-DCMAKE_BUILD_TYPE=Debug",
        "-DCTK_BOOST_BUILD_PYTHON=OFF",
        "-DCTK_BOOST_BUILD_TESTS=ON",
        "-DCTK_BOOST_BUILD_FUZZ=OFF",
        "-DCTK_BOOST_ENABLE_SANITIZERS=ON",
    ]
    _run_cmd(configure_cmd)
    _run_cmd(["cmake", "--build", str(BUILD_SAN_DIR), "--parallel"])
    _run_cpp_tests(BUILD_SAN_DIR)


def _run_python_tests() -> None:
    _run_cmd(_python_test_cmd("tests/python"))


def _run_hypothesis_fuzzer() -> None:
    _run_cmd(_python_test_cmd("tests/fuzz/test_fuzz_monkeypatch.py"))


def _build_libfuzzer() -> None:
    if not shutil.which("cmake"):
        raise RuntimeError("cmake not found on PATH.")
    clangxx = _find_clangxx()
    configure_cmd = [
        "cmake",
        "-S", str(ROOT),
        "-B", str(BUILD_FUZZ_DIR),
        *_cmake_generator_args(),
        "-DCMAKE_BUILD_TYPE=Debug",
        f"-DCMAKE_CXX_COMPILER={clangxx}",
        "-DCTK_BOOST_BUILD_PYTHON=OFF",
        "-DCTK_BOOST_BUILD_TESTS=OFF",
        "-DCTK_BOOST_BUILD_FUZZ=ON",
        "-DCTK_BOOST_ENABLE_SANITIZERS=OFF",
    ]
    _run_cmd(configure_cmd)
    _run_cmd(["cmake", "--build", str(BUILD_FUZZ_DIR), "--target", "ctk_boost_fuzz", "--parallel"])


def _run_libfuzzer(fuzz_seconds: int) -> None:
    fuzz_bin = BUILD_FUZZ_DIR / ("ctk_boost_fuzz.exe" if sys.platform == "win32" else "ctk_boost_fuzz")
    if not fuzz_bin.exists():
        raise RuntimeError(f"Fuzzer binary not found: {fuzz_bin}")
    FUZZ_CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    _run_cmd([
        str(fuzz_bin),
        str(FUZZ_CORPUS_DIR),
        f"-max_total_time={fuzz_seconds}",
        "-print_final_stats=1",
    ])


def _print_summary(results: list[StepResult]) -> int:
    print("\n=== Summary ===")
    failed = 0
    for res in results:
        status = "PASS" if res.passed else "FAIL"
        suffix = f" ({res.detail})" if res.detail else ""
        print(f"  [{status}] {res.name:<30s} {res.elapsed_s:6.2f}s{suffix}")
        if not res.passed:
            failed += 1
    total = len(results)
    print(f"\n{total - failed}/{total} steps passed.")
    return 1 if failed else 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build ctk_boost and run all C++ tests, Python tests, and fuzzers."
    )
    parser.add_argument(
        "--build-type",
        default="Release",
        choices=["Debug", "Release", "RelWithDebInfo", "ReleaseWithDebInfo"],
        help="CMake build type for the main build (default: Release).",
    )
    parser.add_argument(
        "--fuzz-seconds",
        type=int,
        default=30,
        help="Max runtime in seconds for the libFuzzer target (default: 30).",
    )
    parser.add_argument("--skip-build", action="store_true", help="Skip CMake configure/build steps.")
    parser.add_argument("--skip-cpp-tests", action="store_true", help="Skip C++ GoogleTest suite.")
    parser.add_argument("--skip-python-tests", action="store_true", help="Skip pytest suite (tests/python).")
    parser.add_argument("--skip-fuzz", action="store_true", help="Skip both Hypothesis and libFuzzer fuzzers.")
    parser.add_argument("--skip-libfuzzer", action="store_true", help="Skip only the C++ libFuzzer target.")
    parser.add_argument(
        "--sanitizers",
        action="store_true",
        help="Also build and run C++ unit tests with ASan + UBSan (build-san/).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    results: list[StepResult] = []
    build_cpp_tests = not args.skip_cpp_tests

    if not args.skip_build:
        res = _run_step(
            f"Build ({args.build_type})",
            lambda: _build_main(args.build_type, build_tests=build_cpp_tests),
        )
        results.append(res)

    if build_cpp_tests:
        results.append(_run_step("C++ Unit Tests (ctest)", lambda: _run_cpp_tests(BUILD_DIR)))

    if args.sanitizers:
        results.append(_run_step("C++ Tests (ASan + UBSan)", _build_and_run_sanitizers))

    if not args.skip_python_tests:
        results.append(_run_step("Python Tests (pytest)", _run_python_tests))

    if not args.skip_fuzz:
        results.append(_run_step("Hypothesis Fuzzer", _run_hypothesis_fuzzer))

        if not args.skip_libfuzzer:
            if not args.skip_build:
                build_res = _run_step("Build libFuzzer (Clang)", _build_libfuzzer)
                results.append(build_res)
                if build_res.passed:
                    results.append(
                        _run_step(
                            f"libFuzzer ({args.fuzz_seconds}s)",
                            lambda: _run_libfuzzer(args.fuzz_seconds),
                        )
                    )
            else:
                results.append(
                    _run_step(
                        f"libFuzzer ({args.fuzz_seconds}s)",
                        lambda: _run_libfuzzer(args.fuzz_seconds),
                    )
                )

    return _print_summary(results)


if __name__ == "__main__":
    raise SystemExit(main())
