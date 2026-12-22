#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-${REPO_ROOT}/.venv/bin/python}"
BUILD_DIR="${REPO_ROOT}/build-profile"
OUT_DIR="${SCRIPT_DIR}/results/profile_$(date +%Y%m%d_%H%M%S)"
SCENARIO="${1:-micro_jitter}"
ITERATIONS="${2:-200}"

mkdir -p "${OUT_DIR}"

if ! compgen -G "${BUILD_DIR}/_ctk_boost*.so" > /dev/null; then
    echo "[profile] Building ReleaseWithDebInfo preset into ${BUILD_DIR}..."
    cmake --preset ReleaseWithDebInfo \
        -DPython_EXECUTABLE="${PYTHON_BIN}" \
        -DCPM_asmjit_SOURCE="${REPO_ROOT}/build/_deps/asmjit-src" \
        -DCPM_blend2d_SOURCE="${REPO_ROOT}/build/_deps/blend2d-src" \
        -DCPM_nanobind_SOURCE="${REPO_ROOT}/build/_deps/nanobind-src"
    cmake --build --preset ReleaseWithDebInfo -j"$(nproc)"
fi

EXT_SO="$(compgen -G "${BUILD_DIR}/_ctk_boost*.so" | head -n 1)"
echo "[profile] Using extension: ${EXT_SO}"
echo "[profile] Output directory: ${OUT_DIR}"
echo "[profile] Scenario: ${SCENARIO} (iterations=${ITERATIONS})"

WORK_CMD=(
    xvfb-run -a -s "-screen 0 3840x2160x24"
    "${PYTHON_BIN}" "${SCRIPT_DIR}/bench_resize.py"
    --worker
    --backend ctk_boost
    --scenario "${SCENARIO}"
    --iterations "${ITERATIONS}"
    --warmup 20
    --extension-path "${EXT_SO}"
)

PARANOID=4
if [[ -r /proc/sys/kernel/perf_event_paranoid ]]; then
    PARANOID="$(cat /proc/sys/kernel/perf_event_paranoid)"
fi

CAN_PERF=0
if command -v perf >/dev/null 2>&1; then
    if [[ "${PARANOID}" -le 1 ]] || [[ "$(id -u)" -eq 0 ]]; then
        CAN_PERF=1
    fi
fi

if [[ "${CAN_PERF}" -eq 1 ]]; then
    echo "[profile] Running perf stat (cycles, instructions, cache & branch misses)..."
    perf stat -e cycles,instructions,cache-references,cache-misses,branch-misses \
        -o "${OUT_DIR}/perf_stat.txt" \
        -- "${WORK_CMD[@]}" > "${OUT_DIR}/worker.json"

    echo "[profile] Running perf record (DWARF call graph)..."
    perf record -F 99 -g --call-graph dwarf -o "${OUT_DIR}/perf.data" \
        -- "${WORK_CMD[@]}" > /dev/null
    perf report --stdio --no-children -i "${OUT_DIR}/perf.data" | head -n 80 > "${OUT_DIR}/perf_report_top.txt"
    echo "[profile] Saved perf_stat.txt and perf_report_top.txt to ${OUT_DIR}"
else
    echo "[profile] WARN: perf sampling unavailable (perf_event_paranoid=${PARANOID})."
    echo "[profile] To enable perf without root: sudo sysctl -w kernel.perf_event_paranoid=1"
    echo "[profile] Falling back to built-in C++20/Python phase profiling + cProfile..."
    xvfb-run -a -s "-screen 0 3840x2160x24" \
        "${PYTHON_BIN}" -m cProfile -s tottime \
        "${SCRIPT_DIR}/bench_resize.py" \
        --worker \
        --backend ctk_boost \
        --scenario "${SCENARIO}" \
        --iterations "${ITERATIONS}" \
        --warmup 20 \
        --extension-path "${EXT_SO}" \
        > "${OUT_DIR}/cprofile_output.txt"
    tail -n 1 "${OUT_DIR}/cprofile_output.txt" > "${OUT_DIR}/worker.json" || true
fi

if command -v py-spy >/dev/null 2>&1; then
    echo "[profile] Running py-spy native flamegraph..."
    py-spy record --native -o "${OUT_DIR}/flamegraph.svg" -- "${WORK_CMD[@]}" > /dev/null || true
else
    echo "[profile] NOTE: py-spy not installed (skipping unified Python+C++ SVG flamegraph)."
fi

echo "[profile] Done. Artifacts in ${OUT_DIR}"
