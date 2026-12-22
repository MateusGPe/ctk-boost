"""Interactive CustomTkinter widget showcase with live ctk-boost vs stock toggle.

Run:
    python examples/showcase.py
"""

from __future__ import annotations

import math
import time
import customtkinter as ctk
import ctk_boost

TABLE_ROWS = 30
FEED_CARDS = 60
STRESS_STEPS = 24


def _count_widgets(root: ctk.CTkBaseClass) -> int:
    total = 0
    stack = [root]
    while stack:
        node = stack.pop()
        children = node.winfo_children()
        total += len(children)
        stack.extend(children)
    return total


class ShowcaseApp(ctk.CTk):
    """Demo window showcasing CTk widgets, a dense data table, notebook, and feed."""

    def __init__(self) -> None:
        super().__init__()
        self.title("ctk-boost — CustomTkinter Widget Showcase")
        self.geometry("1040x720")
        self.minsize(820, 560)

        self._use_ctk_boost = ctk_boost.is_patched()
        self._content: ctk.CTkFrame | None = None
        self._last_times: dict[str, float] = {}
        self._stress_running = False
        self._stress_after_id: str | None = None
        self._stress_step = 0

        # Tracked widgets for Stress Repaint animation
        self._stress_bars: list[ctk.CTkProgressBar] = []
        self._stress_sliders: list[ctk.CTkSlider] = []
        self._stress_cards: list[ctk.CTkFrame] = []

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._build_controls()
        self._rebuild_showcase()

    def _build_controls(self) -> None:
        bar = ctk.CTkFrame(self, corner_radius=12, border_width=1)
        bar.grid(row=0, column=0, padx=16, pady=(16, 10), sticky="ew")
        bar.grid_columnconfigure(5, weight=1)

        title = ctk.CTkLabel(
            bar,
            text="Backend",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        title.grid(row=0, column=0, padx=(14, 8), pady=10)

        self._backend_var = ctk.StringVar(
            value="ctk-boost (Blend2D)" if self._use_ctk_boost else "Stock CTk"
        )
        self._backend_switch = ctk.CTkSwitch(
            bar,
            textvariable=self._backend_var,
            command=self._on_toggle_backend,
            onvalue=1,
            offvalue=0,
        )
        if self._use_ctk_boost:
            self._backend_switch.select()
        else:
            self._backend_switch.deselect()
        self._backend_switch.grid(row=0, column=1, padx=(0, 14), pady=10)

        self._theme_seg = ctk.CTkSegmentedButton(
            bar,
            values=["Dark", "Light"],
            command=self._on_toggle_theme,
            corner_radius=8,
        )
        self._theme_seg.set("Dark")
        self._theme_seg.grid(row=0, column=2, padx=6, pady=10)

        self._stress_btn = ctk.CTkButton(
            bar,
            text="Stress Repaint",
            command=self._on_stress_repaint,
            corner_radius=8,
            width=124,
            fg_color="#228855",
            hover_color="#1b6e44",
        )
        self._stress_btn.grid(row=0, column=3, padx=(8, 12), pady=10)

        self._timing_label = ctk.CTkLabel(
            bar,
            text="",
            text_color=("gray25", "gray78"),
            font=ctk.CTkFont(family="monospace", size=12),
        )
        self._timing_label.grid(row=0, column=5, padx=(8, 14), pady=10, sticky="e")

    def _on_toggle_backend(self) -> None:
        self._stop_stress()
        self._use_ctk_boost = bool(self._backend_switch.get())
        if self._use_ctk_boost:
            ctk_boost.patch()
            self._backend_var.set("ctk-boost (Blend2D)")
        else:
            ctk_boost.unpatch()
            self._backend_var.set("Stock CTk")
        self._rebuild_showcase()

    def _on_toggle_theme(self, mode: str) -> None:
        t0 = time.perf_counter()
        ctk.set_appearance_mode(mode.lower())
        self.update_idletasks()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        backend = "ctk-boost" if self._use_ctk_boost else "stock"
        self._timing_label.configure(
            text=f"recolor {mode.lower()} ({backend}): {elapsed_ms:6.1f} ms"
        )

    def _stop_stress(self) -> None:
        if self._stress_after_id is not None:
            try:
                self.after_cancel(self._stress_after_id)
            except Exception:
                pass
            self._stress_after_id = None
        self._stress_running = False
        self._stress_btn.configure(text="Stress Repaint", state="normal")

    def _on_stress_repaint(self) -> None:
        if self._stress_running:
            self._stop_stress()
            return
        self._stress_running = True
        self._stress_step = 0
        self._stress_start = time.perf_counter()
        self._stress_btn.configure(text="Running...")
        self._run_stress_step()

    def _run_stress_step(self) -> None:
        if not self._stress_running:
            return
        if self._stress_step >= STRESS_STEPS:
            total_ms = (time.perf_counter() - self._stress_start) * 1000.0
            backend = "ctk-boost" if self._use_ctk_boost else "stock"
            avg_ms = total_ms / STRESS_STEPS
            self._stop_stress()
            self._timing_label.configure(
                text=f"stress {STRESS_STEPS} frames ({backend}): {total_ms:6.1f} ms ({avg_ms:.1f} ms/frame)"
            )
            return

        phase = self._stress_step / max(1, STRESS_STEPS - 1)
        accents = [("#1f6aa5", "#228855"), ("#2b7a78", "#d97706"), ("#6d28d9", "#0ea5e9")]
        accent_pair = accents[self._stress_step % len(accents)]

        for idx, bar in enumerate(self._stress_bars):
            val = 0.5 + 0.45 * math.sin((phase * 2.0 * math.pi) + idx * 0.6)
            bar.set(max(0.05, min(0.98, val)))
            bar.configure(progress_color=accent_pair[idx % 2])

        for idx, slider in enumerate(self._stress_sliders):
            val = 0.5 + 0.45 * math.cos((phase * 2.0 * math.pi) + idx * 0.7)
            slider.set(max(0.05, min(0.98, val)))

        for idx, card in enumerate(self._stress_cards[:12]):
            if idx % 2 == (self._stress_step % 2):
                card.configure(border_color=accent_pair[0])
            else:
                card.configure(border_color=("gray75", "gray30"))

        self.update_idletasks()
        self._stress_step += 1
        self._stress_after_id = self.after(10, self._run_stress_step)

    def _update_timing_banner(self, backend: str, elapsed_ms: float, widget_count: int) -> None:
        self._last_times[backend] = elapsed_ms
        if "stock" in self._last_times and "ctk-boost" in self._last_times:
            s_ms = self._last_times["stock"]
            c_ms = self._last_times["ctk-boost"]
            ratio = (s_ms / c_ms) if c_ms > 0 else 0.0
            self._timing_label.configure(
                text=f"{widget_count} widgets | stock: {s_ms:.1f} ms | ctk-boost: {c_ms:.1f} ms | {ratio:.2f}x"
            )
        else:
            self._timing_label.configure(
                text=f"{widget_count} widgets | rebuild ({backend}): {elapsed_ms:.1f} ms (toggle to compare)"
            )

    def _rebuild_showcase(self) -> None:
        self._stress_bars.clear()
        self._stress_sliders.clear()
        self._stress_cards.clear()

        if self._content is not None:
            self._content.destroy()

        t0 = time.perf_counter()

        container = ctk.CTkFrame(self, corner_radius=14, border_width=1)
        container.grid(row=1, column=0, padx=16, pady=(0, 16), sticky="nsew")
        container.grid_columnconfigure(0, weight=1)
        container.grid_rowconfigure(0, weight=1)

        notebook = ctk.CTkTabview(container, corner_radius=12)
        notebook.grid(row=0, column=0, padx=12, pady=12, sticky="nsew")

        # Build all tabs eagerly so rebuild timing reflects the entire notebook
        tab_overview = notebook.add("Overview")
        tab_table = notebook.add(f"Data Table ({TABLE_ROWS}×6)")
        tab_feed = notebook.add(f"Scrollable Feed ({FEED_CARDS})")
        tab_controls = notebook.add("Controls & Form")

        self._build_overview_tab(tab_overview)
        self._build_table_tab(tab_table)
        self._build_feed_tab(tab_feed)
        self._build_controls_tab(tab_controls)

        self._content = container
        self.update_idletasks()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        widget_count = _count_widgets(container)

        backend = "ctk-boost" if self._use_ctk_boost else "stock"
        self._update_timing_banner(backend, elapsed_ms, widget_count)

    def _make_card(self, parent: ctk.CTkBaseClass, title: str, row: int, col: int) -> ctk.CTkFrame:
        card = ctk.CTkFrame(parent, corner_radius=12, border_width=1)
        card.grid(row=row, column=col, padx=10, pady=10, sticky="nsew")
        card.grid_columnconfigure(0, weight=1)

        header = ctk.CTkLabel(
            card,
            text=title,
            font=ctk.CTkFont(size=14, weight="bold"),
        )
        header.grid(row=0, column=0, padx=14, pady=(12, 8), sticky="w")
        self._stress_cards.append(card)
        return card

    def _build_overview_tab(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure((0, 1), weight=1, uniform="col")
        parent.grid_rowconfigure((0, 1), weight=1)

        # Buttons card
        btn_card = self._make_card(parent, "Buttons", row=0, col=0)
        ctk.CTkButton(btn_card, text="Primary Button", corner_radius=8).grid(
            row=1, column=0, padx=14, pady=5, sticky="ew"
        )
        ctk.CTkButton(
            btn_card,
            text="Outlined Button",
            fg_color="transparent",
            border_width=2,
            corner_radius=10,
        ).grid(row=2, column=0, padx=14, pady=5, sticky="ew")
        ctk.CTkButton(
            btn_card,
            text="Pill Accent",
            fg_color="#228855",
            hover_color="#1b6e44",
            corner_radius=20,
        ).grid(row=3, column=0, padx=14, pady=5, sticky="ew")
        ctk.CTkButton(
            btn_card,
            text="Disabled Button",
            state="disabled",
            corner_radius=8,
        ).grid(row=4, column=0, padx=14, pady=(5, 14), sticky="ew")

        # Entries & Segmented Button card
        inp_card = self._make_card(parent, "Entries & Segmented Button", row=0, col=1)
        ctk.CTkEntry(inp_card, placeholder_text="Username", corner_radius=8).grid(
            row=1, column=0, padx=14, pady=5, sticky="ew"
        )
        ctk.CTkEntry(
            inp_card,
            placeholder_text="Search...",
            corner_radius=18,
            border_width=2,
        ).grid(row=2, column=0, padx=14, pady=5, sticky="ew")

        entry = ctk.CTkEntry(inp_card, corner_radius=8)
        entry.insert(0, "Editable text value")
        entry.grid(row=3, column=0, padx=14, pady=5, sticky="ew")

        seg = ctk.CTkSegmentedButton(
            inp_card,
            values=["Overview", "Metrics", "Settings"],
            corner_radius=10,
        )
        seg.set("Overview")
        seg.grid(row=4, column=0, padx=14, pady=(8, 14), sticky="ew")

        # Switches & Checkboxes card
        sel_card = self._make_card(parent, "Switches & Checkboxes", row=1, col=0)
        sw1 = ctk.CTkSwitch(sel_card, text="Enable Blend2D acceleration")
        sw1.select()
        sw1.grid(row=1, column=0, padx=14, pady=6, sticky="w")

        sw2 = ctk.CTkSwitch(sel_card, text="Auto-save layout state")
        sw2.grid(row=2, column=0, padx=14, pady=6, sticky="w")

        cb1 = ctk.CTkCheckBox(sel_card, text="Rounded corners", corner_radius=6)
        cb1.select()
        cb1.grid(row=3, column=0, padx=14, pady=6, sticky="w")

        cb2 = ctk.CTkCheckBox(sel_card, text="Show border outlines", corner_radius=6)
        cb2.select()
        cb2.grid(row=4, column=0, padx=14, pady=(6, 14), sticky="w")

        # Slider & Progress card
        prog_card = self._make_card(parent, "Sliders & Progress Bars", row=1, col=1)
        value_label = ctk.CTkLabel(prog_card, text="Value: 65%")
        value_label.grid(row=1, column=0, padx=14, pady=(2, 2), sticky="w")

        progress = ctk.CTkProgressBar(prog_card, height=14, corner_radius=7)
        progress.set(0.65)
        progress.grid(row=2, column=0, padx=14, pady=(4, 12), sticky="ew")
        self._stress_bars.append(progress)

        def on_slider(val: float) -> None:
            progress.set(val)
            value_label.configure(text=f"Value: {int(round(val * 100))}%")

        slider = ctk.CTkSlider(prog_card, from_=0.0, to=1.0, command=on_slider)
        slider.set(0.65)
        slider.grid(row=3, column=0, padx=14, pady=(4, 12), sticky="ew")
        self._stress_sliders.append(slider)

        p2 = ctk.CTkProgressBar(
            prog_card,
            height=14,
            corner_radius=7,
            progress_color="#228855",
        )
        p2.set(0.42)
        p2.grid(row=4, column=0, padx=14, pady=(4, 14), sticky="ew")
        self._stress_bars.append(p2)

    def _build_table_tab(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=1)

        headers = ["", "Service", "Status", "Latency", "Progress", "Action"]
        weights = [0, 2, 1, 1, 2, 1]

        header_bar = ctk.CTkFrame(parent, corner_radius=10, border_width=1)
        header_bar.grid(row=0, column=0, padx=8, pady=(8, 4), sticky="ew")
        for col, (text, w) in enumerate(zip(headers, weights)):
            header_bar.grid_columnconfigure(col, weight=w, uniform=None if col == 0 else "tbl")
            lbl = ctk.CTkLabel(
                header_bar,
                text=text,
                font=ctk.CTkFont(size=12, weight="bold"),
            )
            lbl.grid(row=0, column=col, padx=8, pady=8, sticky="w" if col != 0 else "ew")

        scroll = ctk.CTkScrollableFrame(parent, corner_radius=10, border_width=1)
        scroll.grid(row=1, column=0, padx=8, pady=(0, 8), sticky="nsew")
        for col, w in enumerate(weights):
            scroll.grid_columnconfigure(col, weight=w, uniform=None if col == 0 else "tbl")

        statuses = [
            ("Healthy", "#228855"),
            ("Degraded", "#d97706"),
            ("Scaling", "#1f6aa5"),
            ("Idle", "#6b7280"),
        ]
        services = ["api-gateway", "render-worker", "font-cache", "blit-pool", "layout-sync", "event-bus"]

        for r in range(TABLE_ROWS):
            row_bg = ("gray94", "gray18") if r % 2 == 0 else ("gray89", "gray15")
            status_text, badge_color = statuses[r % len(statuses)]
            svc_name = f"{services[r % len(services)]}-{r + 1:02d}"
            latency_ms = 0.8 + (r * 0.37) % 14.5
            load = 0.15 + ((r * 23) % 80) / 100.0

            cb = ctk.CTkCheckBox(scroll, text="", width=24, corner_radius=5)
            if r % 3 == 0:
                cb.select()
            cb.grid(row=r, column=0, padx=(8, 4), pady=4, sticky="w")

            cell_svc = ctk.CTkFrame(scroll, corner_radius=6, fg_color=row_bg, border_width=1)
            cell_svc.grid(row=r, column=1, padx=3, pady=3, sticky="ew")
            ctk.CTkLabel(cell_svc, text=svc_name, anchor="w").pack(fill="x", padx=8, pady=4)

            badge = ctk.CTkFrame(scroll, corner_radius=10, fg_color=badge_color)
            badge.grid(row=r, column=2, padx=4, pady=4, sticky="ew")
            ctk.CTkLabel(
                badge,
                text=status_text,
                text_color="#ffffff",
                font=ctk.CTkFont(size=11, weight="bold"),
            ).pack(padx=6, pady=3)

            cell_lat = ctk.CTkFrame(scroll, corner_radius=6, fg_color=row_bg, border_width=1)
            cell_lat.grid(row=r, column=3, padx=3, pady=3, sticky="ew")
            ctk.CTkLabel(
                cell_lat,
                text=f"{latency_ms:.1f} ms",
                font=ctk.CTkFont(family="monospace", size=12),
            ).pack(fill="x", padx=6, pady=4)

            bar_cell = ctk.CTkFrame(scroll, corner_radius=6, fg_color=row_bg, border_width=1)
            bar_cell.grid(row=r, column=4, padx=3, pady=3, sticky="ew")
            pb = ctk.CTkProgressBar(bar_cell, height=10, corner_radius=5, progress_color=badge_color)
            pb.set(load)
            pb.pack(fill="x", padx=8, pady=9)
            if r < 12:
                self._stress_bars.append(pb)

            ctk.CTkButton(
                scroll,
                text="Inspect",
                height=26,
                corner_radius=8,
                fg_color="transparent",
                border_width=1,
            ).grid(row=r, column=5, padx=(3, 8), pady=3, sticky="ew")

    def _build_feed_tab(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(0, weight=1)

        scroll = ctk.CTkScrollableFrame(parent, corner_radius=10, border_width=1)
        scroll.grid(row=0, column=0, padx=8, pady=8, sticky="nsew")
        scroll.grid_columnconfigure((0, 1, 2), weight=1, uniform="feed")

        palette = ["#1f6aa5", "#228855", "#d97706", "#6d28d9"]
        for i in range(FEED_CARDS):
            r, c = divmod(i, 3)
            accent = palette[i % len(palette)]
            card = ctk.CTkFrame(scroll, corner_radius=12, border_width=1)
            card.grid(row=r, column=c, padx=6, pady=6, sticky="nsew")
            card.grid_columnconfigure(0, weight=1)
            self._stress_cards.append(card)

            ctk.CTkLabel(
                card,
                text=f"Card #{i + 1:02d}",
                font=ctk.CTkFont(size=13, weight="bold"),
            ).grid(row=0, column=0, padx=10, pady=(10, 2), sticky="w")

            ctk.CTkLabel(
                card,
                text=f"Rounded surface with Blend2D border & bar",
                text_color=("gray30", "gray70"),
                font=ctk.CTkFont(size=11),
                wraplength=220,
                justify="left",
            ).grid(row=1, column=0, padx=10, pady=(0, 6), sticky="w")

            pb = ctk.CTkProgressBar(card, height=8, corner_radius=4, progress_color=accent)
            pb.set(((i * 17) % 85 + 10) / 100.0)
            pb.grid(row=2, column=0, padx=10, pady=(0, 8), sticky="ew")
            if i < 6:
                self._stress_bars.append(pb)

            ctk.CTkButton(
                card,
                text="Open",
                height=26,
                corner_radius=13,
                fg_color=accent,
            ).grid(row=3, column=0, padx=10, pady=(0, 10), sticky="ew")

    def _build_controls_tab(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure((0, 1), weight=1, uniform="ctrl")
        parent.grid_rowconfigure((0, 1), weight=1)

        # Menus & Radios
        menu_card = self._make_card(parent, "OptionMenu, ComboBox & RadioButtons", row=0, col=0)
        opt = ctk.CTkOptionMenu(
            menu_card,
            values=["Blend2D (JIT)", "Blend2D (No-JIT)", "Stock Polygon", "Stock Font"],
            corner_radius=8,
        )
        opt.grid(row=1, column=0, padx=14, pady=6, sticky="ew")

        combo = ctk.CTkComboBox(
            menu_card,
            values=["Corner 0px", "Corner 6px", "Corner 12px", "Corner 20px"],
            corner_radius=8,
        )
        combo.set("Corner 12px")
        combo.grid(row=2, column=0, padx=14, pady=6, sticky="ew")

        radio_var = ctk.IntVar(value=1)
        for idx, label in enumerate(["Fast path (cached)", "Force re-rasterize", "Debug outlines"], start=1):
            ctk.CTkRadioButton(
                menu_card,
                text=label,
                variable=radio_var,
                value=idx,
            ).grid(row=2 + idx, column=0, padx=14, pady=5, sticky="w")

        # Vertical sliders & progress bars
        vert_card = self._make_card(parent, "Vertical Sliders & Progress Bars", row=0, col=1)
        row_box = ctk.CTkFrame(vert_card, fg_color="transparent")
        row_box.grid(row=1, column=0, padx=14, pady=(4, 14), sticky="nsew")
        for i in range(4):
            row_box.grid_columnconfigure(i, weight=1)
            vs = ctk.CTkSlider(row_box, from_=0.0, to=1.0, orientation="vertical", height=160)
            vs.set(0.25 + i * 0.2)
            vs.grid(row=0, column=i, padx=6, pady=4)
            self._stress_sliders.append(vs)

            vp = ctk.CTkProgressBar(row_box, orientation="vertical", height=160, width=14, corner_radius=7)
            vp.set(0.8 - i * 0.18)
            vp.grid(row=0, column=i + 4, padx=6, pady=4)
            self._stress_bars.append(vp)

        # Textbox card
        text_card = self._make_card(parent, "CTkTextbox (with Accelerated Scrollbar)", row=1, col=0)
        tb = ctk.CTkTextbox(text_card, height=160, corner_radius=10, border_width=1)
        tb.grid(row=1, column=0, padx=14, pady=(4, 14), sticky="nsew")
        text_card.grid_rowconfigure(1, weight=1)
        tb.insert(
            "1.0",
            "\n".join(
                f"[Line {i:02d}] ctk-boost accelerates rounded rects, progress bars, sliders, scrollbars, and split buttons."
                for i in range(1, 36)
            ),
        )

        # Scrollable checklist card
        list_card = self._make_card(parent, "Scrollable Form List", row=1, col=1)
        list_card.grid_rowconfigure(1, weight=1)
        sf = ctk.CTkScrollableFrame(list_card, height=150, corner_radius=10, border_width=1)
        sf.grid(row=1, column=0, padx=14, pady=(4, 14), sticky="nsew")
        sf.grid_columnconfigure(0, weight=1)
        for i in range(18):
            row_f = ctk.CTkFrame(sf, corner_radius=8, border_width=1)
            row_f.grid(row=i, column=0, padx=4, pady=3, sticky="ew")
            ctk.CTkSwitch(row_f, text=f"Feature flag #{i + 1:02d}").pack(
                side="left", padx=10, pady=6
            )


def main() -> None:
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    ctk_boost.patch()

    app = ShowcaseApp()
    app.mainloop()


if __name__ == "__main__":
    main()
