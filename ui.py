"""Compact dark Mission Control floating desktop HUD for Ollama + RTX 3060."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from typing import Optional

from config_store import (
    clamp_position,
    get_virtual_screen_bounds,
    load_config,
    save_config,
)
from telemetry import OllamaModelInfo, TelemetryCollector, TelemetrySnapshot
from theme import (
    COLORS,
    FONTS,
    LAYOUT,
    CanvasProgressBar,
    color_for_ratio,
    color_for_temp,
    draw_status_lamp,
    format_bytes_gb,
)


class MonitorHUD:
    """Borderless, movable, multi-monitor-safe Tkinter telemetry HUD."""

    POLL_INTERVAL_S = 1.75
    UI_DRAIN_MS = 150

    def __init__(self, root: tk.Tk, auto_start: bool = True):
        self.root = root
        self.config = load_config()
        self.topmost: bool = bool(self.config.get("topmost", True))
        self.collapsed: bool = bool(self.config.get("collapsed", False))

        self.collector = TelemetryCollector()
        self._queue: queue.Queue[TelemetrySnapshot] = queue.Queue(maxsize=2)
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        self._after_id: Optional[str] = None

        self._drag_origin_x = 0
        self._drag_origin_y = 0
        self._win_origin_x = 0
        self._win_origin_y = 0

        self._setup_window()
        self._build_ui()
        self._apply_collapse_state(save=False)
        self._restore_position()

        if auto_start:
            self.start()

    # ------------------------------------------------------------------
    # Window & layout setup
    # ------------------------------------------------------------------
    def _setup_window(self) -> None:
        self.root.title("Local AI HUD")
        self.root.overrideredirect(True)
        self.root.configure(bg=COLORS["border"])
        self.root.attributes("-topmost", self.topmost)
        self.root.resizable(False, False)

    def _build_ui(self) -> None:
        bw = LAYOUT["border_width"]
        self.frame = tk.Frame(self.root, bg=COLORS["bg"])
        self.frame.pack(fill="both", expand=True, padx=bw, pady=bw)

        self._build_header()

        self.body = tk.Frame(self.frame, bg=COLORS["bg"])
        self.body.pack(
            fill="both",
            expand=True,
            padx=LAYOUT["padding"],
            pady=(LAYOUT["gap"], LAYOUT["padding"]),
        )

        self._build_ollama_panel()
        self._build_throughput_panel()
        self._build_worker_panel()
        self._build_hardware_panel()

    def _make_btn(self, parent: tk.Misc, text: str, command, fg: Optional[str] = None, width: int = 3) -> tk.Label:
        btn = tk.Label(
            parent,
            text=text,
            font=FONTS["button"],
            fg=fg or COLORS["text_secondary"],
            bg=COLORS["titlebar"],
            width=width,
            cursor="hand2",
            pady=2,
        )
        btn.bind("<Enter>", lambda _e: btn.configure(bg=COLORS["hover"], fg=COLORS["text_primary"]))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=COLORS["titlebar"], fg=fg or COLORS["text_secondary"]))
        btn.bind("<Button-1>", lambda _e: command())
        return btn

    def _build_header(self) -> None:
        hdr = tk.Frame(self.frame, bg=COLORS["titlebar"], height=LAYOUT["header_height"])
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        self.header = hdr

        left = tk.Frame(hdr, bg=COLORS["titlebar"])
        left.pack(side="left", fill="y", padx=(8, 4))

        self.lamp_canvas = tk.Canvas(
            left,
            width=12,
            height=12,
            bg=COLORS["titlebar"],
            highlightthickness=0,
            bd=0,
        )
        self.lamp_canvas.pack(side="left", padx=(0, 6))
        draw_status_lamp(self.lamp_canvas, 6, 6, 4, COLORS["offline"])

        self.title_label = tk.Label(
            left,
            text="LOCAL AI HUD",
            font=FONTS["title"],
            fg=COLORS["text_primary"],
            bg=COLORS["titlebar"],
            cursor="fleur",
        )
        self.title_label.pack(side="left")

        right = tk.Frame(hdr, bg=COLORS["titlebar"])
        right.pack(side="right", fill="y", padx=(0, 4))

        self.topmost_btn = self._make_btn(
            right,
            "TOP",
            self.toggle_topmost,
            fg=COLORS["accent"] if self.topmost else COLORS["text_muted"],
            width=4,
        )
        self.topmost_btn.configure(font=FONTS["badge"])
        self.topmost_btn.pack(side="left", padx=1)

        self.collapse_btn = self._make_btn(right, "–", self.toggle_collapse, width=3)
        self.collapse_btn.pack(side="left", padx=1)

        self.close_btn = self._make_btn(right, "×", self.close, fg=COLORS["text_secondary"], width=3)
        self.close_btn.bind("<Enter>", lambda _e: self.close_btn.configure(bg=COLORS["crit"], fg="#ffffff"))
        self.close_btn.pack(side="left", padx=1)

        # Drag bindings across header background, left cluster, and title label
        for widget in (hdr, left, self.title_label, self.lamp_canvas):
            widget.bind("<ButtonPress-1>", self._on_drag_start)
            widget.bind("<B1-Motion>", self._on_drag_motion)
            widget.bind("<ButtonRelease-1>", self._on_drag_end)

    def _make_card(self, title: str, badge_text: str = "IDLE") -> tuple[tk.Frame, tk.Label]:
        outer = tk.Frame(
            self.body,
            bg=COLORS["border"],
        )
        outer.pack(fill="x", pady=(0, LAYOUT["gap"]))

        card = tk.Frame(outer, bg=COLORS["card"])
        card.pack(fill="x", padx=1, pady=1)

        top = tk.Frame(card, bg=COLORS["card"])
        top.pack(fill="x", padx=8, pady=(6, 3))

        tk.Label(
            top,
            text=title,
            font=FONTS["section"],
            fg=COLORS["text_secondary"],
            bg=COLORS["card"],
        ).pack(side="left")

        badge = tk.Label(
            top,
            text=badge_text,
            font=FONTS["badge"],
            fg=COLORS["offline"],
            bg=COLORS["input"],
            padx=5,
            pady=1,
        )
        badge.pack(side="right")

        content = tk.Frame(card, bg=COLORS["card"])
        content.pack(fill="x", padx=8, pady=(0, 7))
        return content, badge

    def _make_kv_row(self, parent: tk.Misc, label: str, initial: str = "--") -> tk.Label:
        row = tk.Frame(parent, bg=COLORS["card"])
        row.pack(fill="x", pady=1)
        tk.Label(row, text=label, font=FONTS["label"], fg=COLORS["text_muted"], bg=COLORS["card"]).pack(side="left")
        val = tk.Label(row, text=initial, font=FONTS["value"], fg=COLORS["text_primary"], bg=COLORS["card"])
        val.pack(side="right")
        return val

    def _build_ollama_panel(self) -> None:
        c, badge = self._make_card("OLLAMA MODEL", "OFFLINE")
        self.ollama_badge = badge

        self.model_name_lbl = tk.Label(
            c,
            text="Waiting for telemetry...",
            font=FONTS["value"],
            fg=COLORS["text_primary"],
            bg=COLORS["card"],
            anchor="w",
        )
        self.model_name_lbl.pack(fill="x", pady=(0, 2))

        self.model_meta_lbl = self._make_kv_row(c, "Footprint / Ctx", "--")
        self.model_vram_lbl = self._make_kv_row(c, "VRAM Offload", "--")

        self.model_vram_bar = CanvasProgressBar(
            c,
            width=LAYOUT["width"] - 42,
            height=LAYOUT["bar_height"],
            fill_color=COLORS["vram_fill"],
        )
        self.model_vram_bar.pack(fill="x", pady=(2, 3))

        self.model_ttl_lbl = self._make_kv_row(c, "Keep-Alive", "--")

    def _build_throughput_panel(self) -> None:
        c, badge = self._make_card("THROUGHPUT & KV", "IDLE")
        self.slot_badge = badge

        self.prompt_tps_lbl = self._make_kv_row(c, "Prompt Eval", "--")
        self.gen_tps_lbl = self._make_kv_row(c, "Generation", "--")
        self.kv_cache_lbl = self._make_kv_row(c, "KV Cache Reuse", "--")

    def _build_hardware_panel(self) -> None:
        c, badge = self._make_card("RTX 3060 / SYSTEM", "GPU")
        self.gpu_badge = badge

        self.gpu_util_lbl = self._make_kv_row(c, "GPU Util", "--")
        self.gpu_util_bar = CanvasProgressBar(
            c,
            width=LAYOUT["width"] - 42,
            height=LAYOUT["bar_height"],
            fill_color=COLORS["gpu_fill"],
        )
        self.gpu_util_bar.pack(fill="x", pady=(2, 3))

        self.gpu_vram_lbl = self._make_kv_row(c, "VRAM Used", "--")
        self.gpu_vram_bar = CanvasProgressBar(
            c,
            width=LAYOUT["width"] - 42,
            height=LAYOUT["bar_height"],
            fill_color=COLORS["vram_fill"],
        )
        self.gpu_vram_bar.pack(fill="x", pady=(2, 3))

        self.gpu_stats_lbl = self._make_kv_row(c, "Temp / Power / Clk", "--")

        self.ram_lbl = self._make_kv_row(c, "System RAM", "--")
        self.ram_bar = CanvasProgressBar(
            c,
            width=LAYOUT["width"] - 42,
            height=LAYOUT["bar_height"],
            fill_color=COLORS["ram_fill"],
        )
        self.ram_bar.pack(fill="x", pady=(2, 6))

    def _build_worker_panel(self) -> None:
        c, badge = self._make_card("OPENCODE WORKER", "IDLE")
        self.worker_badge = badge
        self.worker_action_lbl = self._make_kv_row(c, "Action", "Idle")
        self.worker_elapsed_lbl = self._make_kv_row(c, "Elapsed", "--")
        self.worker_ctx_lbl = self._make_kv_row(c, "Context", "--")
        self.worker_ctx_bar = CanvasProgressBar(c, width=LAYOUT["width"] - 42, height=LAYOUT["bar_height"], fill_color=COLORS["accent"])
        self.worker_ctx_bar.pack(fill="x", pady=(2, 3))
        self.worker_recent_lbl = tk.Label(c, text="No recent actions", font=FONTS["label"], fg=COLORS["text_muted"], bg=COLORS["card"], anchor="w", justify="left")
        self.worker_recent_lbl.pack(fill="x", pady=(1, 0))

    # ------------------------------------------------------------------
    # Window positioning, drag, topmost, collapse, close
    # ------------------------------------------------------------------
    def _current_height(self) -> int:
        self.root.update_idletasks()
        extra = 0 if self.collapsed else 16
        return max(LAYOUT["header_height"], self.frame.winfo_reqheight() + extra)

    def _restore_position(self) -> None:
        w = LAYOUT["width"]
        h = self._current_height()
        bounds = get_virtual_screen_bounds()
        left, top, bw, bh = bounds
        raw_x = self.config.get("x")
        raw_y = self.config.get("y")
        if isinstance(raw_x, (int, float)) and isinstance(raw_y, (int, float)):
            x, y = clamp_position(int(raw_x), int(raw_y), w, h, bounds)
        else:
            x = left + bw - w - 24
            y = top + 24
            x, y = clamp_position(x, y, w, h, bounds)
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _save_state(self) -> None:
        try:
            self.config["x"] = int(self.root.winfo_x())
            self.config["y"] = int(self.root.winfo_y())
        except Exception:
            pass
        self.config["topmost"] = bool(self.topmost)
        self.config["collapsed"] = bool(self.collapsed)
        save_config(self.config)

    def _on_drag_start(self, event: tk.Event) -> None:
        self._drag_origin_x = int(event.x_root)
        self._drag_origin_y = int(event.y_root)
        self._win_origin_x = int(self.root.winfo_x())
        self._win_origin_y = int(self.root.winfo_y())

    def _on_drag_motion(self, event: tk.Event) -> None:
        dx = int(event.x_root) - self._drag_origin_x
        dy = int(event.y_root) - self._drag_origin_y
        new_x = self._win_origin_x + dx
        new_y = self._win_origin_y + dy
        self.root.geometry(f"+{new_x}+{new_y}")

    def _on_drag_end(self, _event: tk.Event) -> None:
        self._save_state()

    def toggle_topmost(self) -> None:
        self.topmost = not self.topmost
        self.root.attributes("-topmost", self.topmost)
        color = COLORS["accent"] if self.topmost else COLORS["text_muted"]
        self.topmost_btn.configure(fg=color)
        # Keep leave handler synced with active state
        self.topmost_btn.bind("<Leave>", lambda _e: self.topmost_btn.configure(bg=COLORS["titlebar"], fg=color))
        self._save_state()

    def _apply_collapse_state(self, save: bool = True) -> None:
        if self.collapsed:
            self.body.pack_forget()
            self.collapse_btn.configure(text="+")
        else:
            self.body.pack(
                fill="both",
                expand=True,
                padx=LAYOUT["padding"],
                pady=(LAYOUT["gap"], LAYOUT["padding"]),
            )
            self.collapse_btn.configure(text="–")
        w = LAYOUT["width"]
        h = self._current_height()
        x = int(self.root.winfo_x())
        y = int(self.root.winfo_y())
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        if save:
            self._save_state()

    def toggle_collapse(self) -> None:
        self.collapsed = not self.collapsed
        self._apply_collapse_state(save=True)

    # ------------------------------------------------------------------
    # Background polling loop & UI updates
    # ------------------------------------------------------------------
    def start(self) -> None:
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return
        self._stop_event.clear()
        self._worker_thread = threading.Thread(target=self._poll_loop, daemon=True, name="TelemetryPoller")
        self._worker_thread.start()
        self._after_id = self.root.after(self.UI_DRAIN_MS, self._drain_queue)

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            snapshot = self.collector.collect()
            if self._stop_event.is_set():
                break
            try:
                if self._queue.full():
                    self._queue.get_nowait()
                self._queue.put_nowait(snapshot)
            except (queue.Empty, queue.Full):
                pass
            self._stop_event.wait(self.POLL_INTERVAL_S)

    def _drain_queue(self) -> None:
        if self._stop_event.is_set():
            return
        latest: Optional[TelemetrySnapshot] = None
        while True:
            try:
                latest = self._queue.get_nowait()
            except queue.Empty:
                break
        if latest is not None:
            self.apply_snapshot(latest)
        self._after_id = self.root.after(self.UI_DRAIN_MS, self._drain_queue)

    def _format_ttl(self, model: OllamaModelInfo) -> str:
        secs = model.remaining_seconds()
        if secs is None:
            return "--"
        if secs >= 3600:
            return f"{secs // 3600}h {(secs % 3600) // 60:02d}m"
        return f"{secs // 60:02d}:{secs % 60:02d}"

    def _format_elapsed(self, seconds: Optional[int]) -> str:
        if seconds is None:
            return "--"
        return f"{seconds // 60:02d}:{seconds % 60:02d}"

    def apply_snapshot(self, snap: TelemetrySnapshot) -> None:
        # --- Ollama Panel ---
        ol = snap.ollama
        if not ol.online:
            self.ollama_badge.configure(text="OFFLINE", fg=COLORS["crit"])
            draw_status_lamp(self.lamp_canvas, 6, 6, 4, COLORS["crit"])
            self.model_name_lbl.configure(text="Ollama unreachable", fg=COLORS["text_muted"])
            self.model_meta_lbl.configure(text="--")
            self.model_vram_lbl.configure(text="--")
            self.model_vram_bar.set_value(0.0, COLORS["offline"], "OFFLINE")
            self.model_ttl_lbl.configure(text="--")
        elif not ol.models:
            self.ollama_badge.configure(text=f"IDLE ({ol.available_count})", fg=COLORS["warn"])
            draw_status_lamp(self.lamp_canvas, 6, 6, 4, COLORS["warn"])
            self.model_name_lbl.configure(text="No model loaded", fg=COLORS["text_secondary"])
            self.model_meta_lbl.configure(text=f"{ol.available_count} installed")
            self.model_vram_lbl.configure(text="0% VRAM")
            self.model_vram_bar.set_value(0.0, COLORS["offline"], "IDLE")
            self.model_ttl_lbl.configure(text="--")
        else:
            m = ol.models[0]
            extra = f" (+{len(ol.models) - 1})" if len(ol.models) > 1 else ""
            self.ollama_badge.configure(text="LOADED", fg=COLORS["ok"])
            lamp_color = COLORS["accent"] if snap.log.slot_state == "ACTIVE" else COLORS["ok"]
            draw_status_lamp(self.lamp_canvas, 6, 6, 4, lamp_color)
            self.model_name_lbl.configure(text=f"{m.name}{extra}", fg=COLORS["text_primary"])
            ctx_str = f"{m.context_length:,}" if m.context_length else "--"
            self.model_meta_lbl.configure(text=f"{format_bytes_gb(m.size_bytes)}  |  ctx {ctx_str}")
            vram_pct = int(round(m.vram_ratio * 100))
            ram_pct = 100 - vram_pct
            self.model_vram_lbl.configure(text=f"{vram_pct}% VRAM / {ram_pct}% RAM")
            bar_color = COLORS["vram_fill"] if vram_pct >= 80 else COLORS["warn"]
            self.model_vram_bar.set_value(m.vram_ratio, bar_color, f"{format_bytes_gb(m.size_vram_bytes)}")
            self.model_ttl_lbl.configure(text=self._format_ttl(m))

        # --- Throughput & KV Panel ---
        lg = snap.log
        if lg.slot_state == "ACTIVE":
            self.slot_badge.configure(text="ACTIVE", fg=COLORS["accent"])
        elif lg.log_available:
            self.slot_badge.configure(text="IDLE", fg=COLORS["ok"])
        else:
            self.slot_badge.configure(text="NO LOG", fg=COLORS["offline"])

        if lg.prompt_eval_tps is not None:
            tok_part = f" ({lg.prompt_eval_tokens}t)" if lg.prompt_eval_tokens is not None else ""
            self.prompt_tps_lbl.configure(text=f"{lg.prompt_eval_tps:.1f} tok/s{tok_part}")
        else:
            self.prompt_tps_lbl.configure(text="--")

        if lg.gen_tps is not None:
            self.gen_tps_lbl.configure(text=f"{lg.gen_tps:.1f} tok/s")
        else:
            self.gen_tps_lbl.configure(text="--")

        if lg.cached_tokens is not None and lg.prompt_tokens:
            pct = (lg.cached_tokens / lg.prompt_tokens) * 100.0
            self.kv_cache_lbl.configure(text=f"{lg.cached_tokens:,}/{lg.prompt_tokens:,} ({pct:.0f}%)")
        elif lg.cached_tokens is not None:
            self.kv_cache_lbl.configure(text=f"{lg.cached_tokens:,} tok")
        else:
            self.kv_cache_lbl.configure(text="--")

        # --- OpenCode Worker Panel ---
        w = snap.worker
        if w.active:
            self.worker_badge.configure(text="ACTIVE", fg=COLORS["accent"])
        elif w.available:
            self.worker_badge.configure(text="IDLE", fg=COLORS["ok"])
        else:
            self.worker_badge.configure(text="N/A", fg=COLORS["offline"])

        action = w.current_action or "Idle"
        if len(action) > 26:
            action = action[:23] + "..."
        self.worker_action_lbl.configure(text=action)
        self.worker_elapsed_lbl.configure(text=self._format_elapsed(w.elapsed_seconds) if w.active else "--")

        if lg.prompt_tokens is not None and lg.n_ctx_slot:
            c_ratio = max(0.0, min(1.0, lg.prompt_tokens / lg.n_ctx_slot))
            c_pct = int(round(c_ratio * 100))
            self.worker_ctx_lbl.configure(text=f"{lg.prompt_tokens:,} / {lg.n_ctx_slot:,} ({c_pct}%)")
            self.worker_ctx_bar.set_value(c_ratio, color_for_ratio(c_ratio, 0.70, 0.88), f"{c_pct}%")
        else:
            self.worker_ctx_lbl.configure(text="--")
            self.worker_ctx_bar.set_value(0.0, COLORS["offline"], "--")

        if w.recent_actions:
            recent_lines = "\n".join(f"• {a}" for a in w.recent_actions[:3])
            self.worker_recent_lbl.configure(text=recent_lines, fg=COLORS["text_secondary"])
        else:
            self.worker_recent_lbl.configure(text="No recent actions", fg=COLORS["text_muted"])

        # --- Hardware Panel ---
        gpu = snap.gpu
        if gpu.available:
            short_name = gpu.name.replace("NVIDIA GeForce ", "").strip() or "GPU"
            self.gpu_badge.configure(text=short_name, fg=COLORS["accent"])
            u_ratio = max(0.0, min(1.0, gpu.util_pct / 100.0))
            self.gpu_util_lbl.configure(text=f"{gpu.util_pct:.0f}%")
            self.gpu_util_bar.set_value(u_ratio, color_for_ratio(u_ratio, 0.75, 0.92), f"{gpu.util_pct:.0f}%")

            v_ratio = (gpu.vram_used_mib / gpu.vram_total_mib) if gpu.vram_total_mib > 0 else 0.0
            self.gpu_vram_lbl.configure(text=f"{gpu.vram_used_mib:.0f} / {gpu.vram_total_mib:.0f} MiB")
            self.gpu_vram_bar.set_value(
                v_ratio,
                color_for_ratio(v_ratio, 0.80, 0.93),
                f"{gpu.vram_used_mib / 1024:.1f} / {gpu.vram_total_mib / 1024:.1f} GB",
            )
            t_color = color_for_temp(gpu.temp_c)
            self.gpu_stats_lbl.configure(
                text=f"{gpu.temp_c:.0f}°C  |  {gpu.power_w:.0f}W  |  {gpu.clock_mhz:.0f} MHz",
                fg=t_color,
            )
        else:
            self.gpu_badge.configure(text="N/A", fg=COLORS["offline"])
            self.gpu_util_lbl.configure(text="--")
            self.gpu_util_bar.set_value(0.0, COLORS["offline"], "N/A")
            self.gpu_vram_lbl.configure(text="--")
            self.gpu_vram_bar.set_value(0.0, COLORS["offline"], "N/A")
            self.gpu_stats_lbl.configure(text="nvidia-smi unavailable", fg=COLORS["text_muted"])

        ram = snap.ram
        if ram.total_bytes > 0:
            r_ratio = max(0.0, min(1.0, ram.used_bytes / ram.total_bytes))
            self.ram_lbl.configure(text=f"{format_bytes_gb(ram.used_bytes)} / {format_bytes_gb(ram.total_bytes)}")
            self.ram_bar.set_value(r_ratio, color_for_ratio(r_ratio, 0.75, 0.90), f"{ram.percent:.0f}%")
        else:
            self.ram_lbl.configure(text="--")
            self.ram_bar.set_value(0.0, COLORS["offline"], "--")

    def close(self) -> None:
        self._stop_event.set()
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
        self._save_state()
        try:
            self.root.destroy()
        except Exception:
            pass
