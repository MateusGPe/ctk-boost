"""Benchmark drawing 500 rounded rectangles before vs after ctk_boost.patch()."""

import time
import customtkinter as ctk
from customtkinter.windows.widgets.core_rendering import CTkCanvas, DrawEngine


def run_benchmark(label: str, count: int = 500) -> float:
    root = ctk.CTk()
    root.withdraw()

    canvas = CTkCanvas(root, width=220, height=64, highlightthickness=0)
    canvas.pack()
    engine = DrawEngine(canvas)
    root.update_idletasks()

    t0 = time.perf_counter()
    for i in range(count):
        r = 6 + (i % 18)
        bw = 1 + (i % 4)
        fg = "#1f6aa5" if (i % 2 == 0) else "#228855"
        bd = "#ffffff" if (i % 3 == 0) else "#333333"
        engine.draw_rounded_rect_with_border(200, 48, r, bw)
        canvas.itemconfig("inner_parts", fill=fg, outline=fg)
        canvas.itemconfig("border_parts", fill=bd, outline=bd)
    root.update_idletasks()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    canvas.destroy()
    root.destroy()
    print(f"{label:24s}: {elapsed_ms:8.2f} ms ({count} rects, {elapsed_ms / count:.3f} ms/rect)")
    return elapsed_ms


def main() -> None:
    import ctk_boost

    base_ms = run_benchmark("CustomTkinter (stock)")
    ctk_boost.patch()
    try:
        patched_ms = run_benchmark("CustomTkinter + ctk-boost")
    finally:
        ctk_boost.unpatch()

    if patched_ms > 0:
        print(f"Speedup                 : {base_ms / patched_ms:.2f}x")


if __name__ == "__main__":
    main()
