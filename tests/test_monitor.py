"""Unit and headless smoke tests for Local AI Monitor."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import tkinter as tk
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from config_store import clamp_position
from telemetry import (
    GpuSnapshot,
    LogMetrics,
    OllamaLogTailer,
    OllamaModelInfo,
    OllamaSnapshot,
    RamSnapshot,
    TelemetrySnapshot,
    WorkerSnapshot,
    _dedupe_recent_actions,
    _format_tool_action,
    fetch_ollama_snapshot,
    fetch_opencode_worker_snapshot,
    parse_nvidia_smi_output,
)
from ui import MonitorHUD


class TestMonitor(unittest.TestCase):
    def test_ollama_offline_fallback(self) -> None:
        snap = fetch_ollama_snapshot("http://127.0.0.1:19999", timeout=0.3)
        self.assertFalse(snap.online)
        self.assertEqual(snap.models, [])
        self.assertEqual(snap.available_count, 0)

    def test_model_vram_ratio_and_ttl(self) -> None:
        model = OllamaModelInfo(
            name="qwen3-coder-30b-32k:latest",
            size_bytes=20575158269,
            size_vram_bytes=10609470995,
            context_length=32768,
            expires_at="2026-12-19T14:14:34.2336771-06:00",
        )
        self.assertAlmostEqual(model.vram_ratio, 10609470995 / 20575158269, places=4)
        tz = timezone(timedelta(hours=-6))
        now = datetime(2026, 12, 19, 14, 13, 4, 233677, tzinfo=tz)
        self.assertEqual(model.remaining_seconds(now=now), 90)

    def test_log_tailer_incremental(self) -> None:
        sample = "\n".join(
            [
                "slot launch_slot_: id  0 | task 9158 | processing task, is_child = 0",
                "slot   operator(): id  0 | task 9158 | new prompt, n_ctx_slot = 32768, n_keep = 4, task.n_tokens = 10385",
                "slot   operator(): id  0 | task 9158 | cached n_tokens = 10243, memory_seq_rm [10243, end)",
                "slot print_timing: id  0 | task 9158 | prompt eval time =     776.45 ms /   142 tokens (    5.47 ms per token,   182.88 tokens per second)",
                "slot print_timing: id  0 | task 9158 |        eval time =    2822.32 ms /    55 tokens (   52.27 ms per token,    19.13 tokens per second)",
                "slot      release: id  0 | task 9158 | stop processing: n_tokens = 10439, truncated = 0",
                "srv  update_slots: all slots are idle",
            ]
        ) + "\n"

        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False, suffix=".log") as tf:
            tf.write(sample)
            path = tf.name

        try:
            tailer = OllamaLogTailer(log_path=path)
            m1 = tailer.poll()
            self.assertTrue(m1.log_available)
            self.assertEqual(m1.n_ctx_slot, 32768)
            self.assertEqual(m1.prompt_tokens, 10385)
            self.assertEqual(m1.cached_tokens, 10243)
            self.assertEqual(m1.prompt_eval_tokens, 142)
            self.assertAlmostEqual(m1.prompt_eval_tps, 182.88, places=2)
            self.assertEqual(m1.gen_tokens, 55)
            self.assertAlmostEqual(m1.gen_tps, 19.13, places=2)
            self.assertEqual(m1.slot_state, "IDLE")

            offset_before = tailer._offset
            with open(path, "a", encoding="utf-8") as af:
                af.write("slot print_timing: id  0 | task 9214 | n_gen =    100, tg =  18.14 t/s, tg_3s =  18.33 t/s\n")

            m2 = tailer.poll()
            self.assertGreater(tailer._offset, offset_before)
            self.assertEqual(m2.gen_tokens, 100)
            self.assertAlmostEqual(m2.gen_tps, 18.14, places=2)
            self.assertAlmostEqual(m2.gen_tps_3s, 18.33, places=2)
            self.assertEqual(m2.slot_state, "ACTIVE")
        finally:
            os.remove(path)

    def test_parse_nvidia_smi_noheader(self) -> None:
        raw = "NVIDIA GeForce RTX 3060, 42, 11357, 12288, 63, 145.5, 1777"
        gpu = parse_nvidia_smi_output(raw)
        self.assertTrue(gpu.available)
        self.assertEqual(gpu.name, "NVIDIA GeForce RTX 3060")
        self.assertAlmostEqual(gpu.util_pct, 42.0)
        self.assertAlmostEqual(gpu.vram_used_mib, 11357.0)
        self.assertAlmostEqual(gpu.vram_total_mib, 12288.0)
        self.assertAlmostEqual(gpu.temp_c, 63.0)
        self.assertAlmostEqual(gpu.power_w, 145.5)
        self.assertAlmostEqual(gpu.clock_mhz, 1777.0)

    def test_clamp_position_multimonitor(self) -> None:
        bounds = (-1920, 0, 3840, 1080)
        # Secondary monitor (negative X) stays intact
        self.assertEqual(clamp_position(-1800, 100, 340, 300, bounds), (-1800, 100))
        # Out-of-bounds right/bottom clamps cleanly back inside bounds
        cx, cy = clamp_position(5000, 2000, 340, 300, bounds)
        self.assertGreaterEqual(cx, -1920)
        self.assertLessEqual(cx, 1920 - 340)
        self.assertGreaterEqual(cy, 0)
        self.assertLessEqual(cy, 1080 - 300)

    def test_format_tool_action(self) -> None:
        self.assertEqual(_format_tool_action("read", {"filePath": r"C:\CODE\local-ai-monitor\ui.py"}), "Reading ui.py")
        self.assertEqual(_format_tool_action("edit", {"path": r"C:\CODE\local-ai-monitor\telemetry.py"}), "Editing telemetry.py")
        self.assertEqual(_format_tool_action("write", {"file_path": "notes.md"}), "Writing notes.md")
        self.assertEqual(_format_tool_action("shell", {"command": "python -m unittest discover -v"}), "Running verification")
        self.assertEqual(_format_tool_action("bash", {"command": "dir"}), "Running command")

    def test_dedupe_recent_actions(self) -> None:
        raw = [
            "Editing ui.py",
            "Editing ui.py",
            "Editing ui.py",
            "Running verification",
            "Reading telemetry.py",
            "Reading telemetry.py",
            "Writing notes.md",
        ]
        self.assertEqual(
            _dedupe_recent_actions(raw, limit=3),
            ["Editing ui.py (x3)", "Running verification", "Reading telemetry.py (x2)"],
        )
        self.assertEqual(_dedupe_recent_actions([], limit=3), [])

    def test_opencode_worker_snapshot_sqlite(self) -> None:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".db") as tf:
            db_path = tf.name
        try:
            con = sqlite3.connect(db_path)
            con.execute(
                "CREATE TABLE session_v2 (id TEXT, title TEXT, time_updated INT, time_busy INT, time_idle INT)"
            )
            con.execute(
                "CREATE TABLE session_part (session_id TEXT, type TEXT, time_updated INT, data TEXT)"
            )
            con.execute(
                "INSERT INTO session_v2 VALUES (?, ?, ?, ?, ?)",
                ("s1", "Add worker HUD", 100_000, 90_000, 80_000),
            )
            parts = [
                ("s1", "tool", 96_000, json.dumps({"name": "edit", "state": {"input": {"filePath": r"C:\CODE\local-ai-monitor\ui.py"}}})),
                ("s1", "tool", 95_000, json.dumps({"name": "edit", "state": {"input": {"filePath": r"C:\CODE\local-ai-monitor\ui.py"}}})),
                ("s1", "tool", 94_000, json.dumps({"name": "shell", "state": {"input": {"command": "python -m unittest"}}})),
                ("s1", "tool", 93_000, json.dumps({"name": "read", "state": {"input": {"path": r"C:\CODE\local-ai-monitor\telemetry.py"}}})),
                ("s1", "tool", 92_000, json.dumps({"name": "write", "state": {"input": {"file_path": "ignored.txt"}}})),
            ]
            con.executemany("INSERT INTO session_part VALUES (?, ?, ?, ?)", parts)
            con.commit()
            con.close()

            # Fresh + CLI running -> ACTIVE with deduplicated actions
            snap = fetch_opencode_worker_snapshot(db_path=db_path, now_ms=135_000, cli_running=True)
            self.assertTrue(snap.available)
            self.assertTrue(snap.active)
            self.assertEqual(snap.session_title, "Add worker HUD")
            self.assertEqual(snap.elapsed_seconds, 45)
            self.assertEqual(snap.current_action, "Editing ui.py (x2)")
            self.assertEqual(
                snap.recent_actions,
                ["Editing ui.py (x2)", "Running verification", "Reading telemetry.py"],
            )

            # Stale (>60s since time_busy / time_updated) -> IDLE even if CLI is running
            stale = fetch_opencode_worker_snapshot(db_path=db_path, now_ms=200_000, stale_after_s=60, cli_running=True)
            self.assertTrue(stale.available)
            self.assertFalse(stale.active)
            self.assertIsNone(stale.elapsed_seconds)
            self.assertEqual(stale.current_action, "Idle")

            # CLI not running -> IDLE even if fresh
            stopped = fetch_opencode_worker_snapshot(db_path=db_path, now_ms=135_000, cli_running=False)
            self.assertTrue(stopped.available)
            self.assertFalse(stopped.active)
            self.assertEqual(stopped.current_action, "Idle")

            # Missing DB falls back gracefully
            missing = fetch_opencode_worker_snapshot(db_path=db_path + ".missing")
            self.assertFalse(missing.available)
            self.assertFalse(missing.active)
        finally:
            os.remove(db_path)

    def test_hud_headless_smoke(self) -> None:
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")

        root.withdraw()
        with patch("ui.save_config"):
            hud = MonitorHUD(root, auto_start=False)
            snap = TelemetrySnapshot(
                timestamp=1.0,
                ollama=OllamaSnapshot(
                    online=True,
                    models=[
                        OllamaModelInfo(
                            name="qwen3-coder-30b-32k:latest",
                            size_bytes=20575158269,
                            size_vram_bytes=10609470995,
                            context_length=32768,
                            expires_at="2026-12-19T14:14:34.2336771-06:00",
                        )
                    ],
                    available_count=5,
                ),
                log=LogMetrics(
                    prompt_eval_tps=182.88,
                    prompt_eval_tokens=142,
                    gen_tps=18.14,
                    cached_tokens=10243,
                    prompt_tokens=10385,
                    n_ctx_slot=32768,
                    slot_state="ACTIVE",
                    log_available=True,
                ),
                gpu=GpuSnapshot(
                    available=True,
                    name="NVIDIA GeForce RTX 3060",
                    util_pct=65.0,
                    vram_used_mib=11357.0,
                    vram_total_mib=12288.0,
                    temp_c=64.0,
                    power_w=135.0,
                    clock_mhz=1777.0,
                ),
                ram=RamSnapshot(used_bytes=18 * 1024**3, total_bytes=32 * 1024**3, percent=56.0),
                worker=WorkerSnapshot(
                    available=True,
                    active=True,
                    session_title="Update HUD",
                    current_action="Editing ui.py",
                    elapsed_seconds=125,
                    recent_actions=["Editing ui.py", "Running verification", "Reading telemetry.py"],
                ),
            )
            hud.apply_snapshot(snap)
            self.assertEqual(hud.worker_badge.cget("text"), "ACTIVE")
            self.assertEqual(hud.worker_action_lbl.cget("text"), "Editing ui.py")
            self.assertEqual(hud.worker_elapsed_lbl.cget("text"), "02:05")
            self.assertIn("10,385 / 32,768", hud.worker_ctx_lbl.cget("text"))
            self.assertIn("• Editing ui.py", hud.worker_recent_lbl.cget("text"))
            was_top = hud.topmost
            hud.toggle_topmost()
            self.assertNotEqual(hud.topmost, was_top)

            was_col = hud.collapsed
            hud.toggle_collapse()
            self.assertNotEqual(hud.collapsed, was_col)
            hud.toggle_collapse()
            self.assertEqual(hud.collapsed, was_col)

            # Simulate drag math
            hud._drag_origin_x = 100
            hud._drag_origin_y = 100
            hud._win_origin_x = -500
            hud._win_origin_y = 200
            evt = type("E", (), {"x_root": 140, "y_root": 125})()
            hud._on_drag_motion(evt)
            hud.close()


if __name__ == "__main__":
    unittest.main()
