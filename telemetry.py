import json
import time
import subprocess
import ctypes
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional, Tuple
import urllib.request
import urllib.error
import sqlite3
from urllib.parse import quote


@dataclass
class OllamaModelInfo:
    name: str
    size_bytes: int
    size_vram_bytes: int
    context_length: int
    expires_at: str
    parameter_size: str = ""
    quantization_level: str = ""
    runner: str = ""

    @property
    def vram_ratio(self) -> float:
        if self.size_bytes <= 0:
            return 0.0
        return max(0.0, min(1.0, self.size_vram_bytes / self.size_bytes))

    def remaining_seconds(self, now: Optional[datetime] = None) -> Optional[int]:
        if not self.expires_at:
            return None
        try:
            s = self.expires_at.strip()
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            # Trim fractional seconds (>6 digits) while preserving timezone suffix
            m = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?([+-]\d{2}:\d{2})?$", s)
            if m:
                frac = (m.group(2) or "")[:7]  # '.' + up to 6 digits
                tz = m.group(3) or ""
                s = f"{m.group(1)}{frac}{tz}"
            expires_dt = datetime.fromisoformat(s)
            if now is None:
                now = datetime.now(tz=expires_dt.tzinfo)
            elif expires_dt.tzinfo is not None and now.tzinfo is None:
                now = now.astimezone()
            return max(0, int((expires_dt - now).total_seconds()))
        except Exception:
            return None


@dataclass
class OllamaSnapshot:
    online: bool
    models: List[OllamaModelInfo]
    available_count: int = 0
    error: str = ""


@dataclass
class LogMetrics:
    prompt_eval_tps: Optional[float] = None
    prompt_eval_tokens: Optional[int] = None
    gen_tps: Optional[float] = None
    gen_tps_3s: Optional[float] = None
    gen_tokens: Optional[int] = None
    cached_tokens: Optional[int] = None
    prompt_tokens: Optional[int] = None
    n_ctx_slot: Optional[int] = None
    slot_state: str = "IDLE"
    log_available: bool = False


@dataclass
class GpuSnapshot:
    available: bool
    name: str = ""
    util_pct: float = 0.0
    vram_used_mib: float = 0.0
    vram_total_mib: float = 0.0
    temp_c: float = 0.0
    power_w: float = 0.0
    clock_mhz: float = 0.0
    error: str = ""


@dataclass
class RamSnapshot:
    used_bytes: int = 0
    total_bytes: int = 0
    percent: float = 0.0


@dataclass
class WorkerSnapshot:
    available: bool = False
    active: bool = False
    session_title: str = ""
    current_action: str = "Idle"
    elapsed_seconds: Optional[int] = None
    recent_actions: List[str] = field(default_factory=list)
    error: str = ""


@dataclass
class TelemetrySnapshot:
    timestamp: float
    ollama: OllamaSnapshot
    log: LogMetrics
    gpu: GpuSnapshot
    ram: RamSnapshot
    worker: WorkerSnapshot = field(default_factory=WorkerSnapshot)


def fetch_ollama_snapshot(base_url: str = "http://127.0.0.1:11434", timeout: float = 1.2) -> OllamaSnapshot:
    base = base_url.rstrip("/")
    try:
        ps_req = urllib.request.Request(f"{base}/api/ps")
        with urllib.request.urlopen(ps_req, timeout=timeout) as ps_resp:
            ps_data = json.loads(ps_resp.read().decode("utf-8", errors="replace"))

        available_count = 0
        try:
            tags_req = urllib.request.Request(f"{base}/api/tags")
            with urllib.request.urlopen(tags_req, timeout=timeout) as tags_resp:
                tags_data = json.loads(tags_resp.read().decode("utf-8", errors="replace"))
            available_count = len(tags_data.get("models", []))
        except Exception:
            available_count = 0

        models: List[OllamaModelInfo] = []
        for ps_model in ps_data.get("models", []):
            details = ps_model.get("details") or {}
            models.append(OllamaModelInfo(
                name=ps_model.get("name") or ps_model.get("model") or "unknown",
                size_bytes=int(ps_model.get("size") or 0),
                size_vram_bytes=int(ps_model.get("size_vram") or 0),
                context_length=int(ps_model.get("context_length") or 0),
                expires_at=str(ps_model.get("expires_at") or ""),
                parameter_size=str(details.get("parameter_size") or ""),
                quantization_level=str(details.get("quantization_level") or ""),
                runner=str(ps_model.get("runner") or ""),
            ))

        return OllamaSnapshot(online=True, models=models, available_count=available_count)
    except Exception as e:
        return OllamaSnapshot(online=False, models=[], available_count=0, error=str(e))


def parse_nvidia_smi_output(text: str) -> GpuSnapshot:
    try:
        lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
        if not lines:
            return GpuSnapshot(available=False, error="Empty nvidia-smi output")

        # --format=csv,noheader,nounits outputs data rows without a header;
        # tolerate a header row if one happens to be present.
        data_line = lines[0]
        if data_line.lower().startswith("name,") and len(lines) > 1:
            data_line = lines[1]

        parts = [p.strip() for p in data_line.split(",")]
        if len(parts) < 7:
            return GpuSnapshot(available=False, error="Insufficient data in nvidia-smi output")

        def _f(val: str) -> float:
            try:
                return float(val)
            except (TypeError, ValueError):
                return 0.0

        return GpuSnapshot(
            available=True,
            name=parts[0],
            util_pct=_f(parts[1]),
            vram_used_mib=_f(parts[2]),
            vram_total_mib=_f(parts[3]),
            temp_c=_f(parts[4]),
            power_w=_f(parts[5]),
            clock_mhz=_f(parts[6]),
        )
    except Exception as e:
        return GpuSnapshot(available=False, error=str(e))


def fetch_gpu_snapshot(timeout: float = 2.0) -> GpuSnapshot:
    try:
        cmd = [
            "nvidia-smi",
            "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,clocks.gr",
            "--format=csv,noheader,nounits"
        ]
        
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=creationflags
        )
        
        if result.returncode == 0:
            return parse_nvidia_smi_output(result.stdout)
        else:
            return GpuSnapshot(available=False, error=f"nvidia-smi failed: {result.stderr}")
    except Exception as e:
        return GpuSnapshot(available=False, error=str(e))


def fetch_ram_snapshot() -> RamSnapshot:
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_uint64),
                ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64),
                ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64),
                ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)

        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            total_bytes = stat.ullTotalPhys
            used_bytes = total_bytes - stat.ullAvailPhys
            percent = stat.dwMemoryLoad
            return RamSnapshot(used_bytes=used_bytes, total_bytes=total_bytes, percent=percent)
        return RamSnapshot()
    except Exception:
        return RamSnapshot()


def _format_tool_action(name: str, tool_input: dict) -> str:
    """Convert tool name and input to a concise plain-English label."""
    if not isinstance(tool_input, dict):
        tool_input = {}
    tname = (name or "").strip().lower()
    if tname in ("read", "edit", "write"):
        verb = {"read": "Reading", "edit": "Editing", "write": "Writing"}[tname]
        path = tool_input.get("filePath") or tool_input.get("path") or tool_input.get("file_path")
        if path and isinstance(path, str):
            return f"{verb} {os.path.basename(path)}"
        return f"{verb} file"
    if tname in ("bash", "shell"):
        command = tool_input.get("command", "")
        if isinstance(command, str) and any(
            k in command.lower() for k in ("unittest", "pytest", "py_compile")
        ):
            return "Running verification"
        return "Running command"
    return tname.capitalize() if tname else "Working"


def _is_opencode_cli_running() -> bool:
    """Check if opencode-cli.exe is currently running."""
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq opencode-cli.exe", "/NH"],
            capture_output=True,
            text=True,
            timeout=1.0,
            creationflags=creationflags
        )
        return "opencode-cli.exe" in res.stdout.lower()
    except Exception:
        return False


def _dedupe_recent_actions(actions: List[str], limit: int = 3) -> List[str]:
    """Collapse consecutive identical entries into 'action (xcount)' when count > 1, otherwise keep action.
    
    Returns at most `limit` items.
    """
    if not actions:
        return []
    
    # Group consecutive identical actions and count them
    grouped = []
    current_action = actions[0]
    count = 1
    
    for action in actions[1:]:
        if action == current_action:
            count += 1
        else:
            grouped.append((current_action, count))
            current_action = action
            count = 1
    grouped.append((current_action, count))
    
    # Format the results
    formatted = []
    for action, cnt in grouped:
        if cnt > 1:
            formatted.append(f"{action} (x{cnt})")
        else:
            formatted.append(action)
    
    # Return at most limit items
    return formatted[:limit]


def fetch_opencode_worker_snapshot(
    db_path: Optional[str] = None,
    now_ms: Optional[int] = None,
    stale_after_s: int = 60,
    cli_running: Optional[bool] = None,
) -> WorkerSnapshot:
    """Read active/latest OpenCode session and recent tool calls from SQLite (read-only)."""
    path = db_path or os.path.join(
        os.path.expanduser("~"), ".local", "share", "opencode", "opencode.db"
    )
    if not path or not os.path.isfile(path):
        return WorkerSnapshot(available=False, error="DB not found")

    if now_ms is None:
        now_ms = int(time.time() * 1000)

    con: Optional[sqlite3.Connection] = None
    try:
        uri_path = os.path.abspath(path).replace("\\", "/")
        uri = f"file:{quote(uri_path, safe='/:')}?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=0.5)
        cur = con.cursor()

        row = cur.execute(
            "SELECT id, title, time_busy, time_idle, time_updated "
            "FROM session_v2 ORDER BY time_updated DESC LIMIT 1"
        ).fetchone()
        if not row:
            return WorkerSnapshot(available=True, active=False, current_action="Idle")

        session_id, title, time_busy, time_idle, time_updated = row
        is_busy = time_busy is not None and (time_idle is None or time_busy > time_idle)
        last_ts = max(time_busy or 0, time_updated or 0)
        stale = (now_ms - last_ts) > stale_after_s * 1000
        running = cli_running if cli_running is not None else _is_opencode_cli_running()
        active = is_busy and (not stale) and running
        elapsed_seconds = max(0, int((now_ms - time_busy) / 1000)) if active else None

        part_rows = cur.execute(
            "SELECT data FROM session_part "
            "WHERE session_id = ? AND type = 'tool' "
            "ORDER BY time_updated DESC LIMIT 12",
            (session_id,),
        ).fetchall()

        raw_actions: List[str] = []
        for (raw_data,) in part_rows:
            if not raw_data:
                continue
            try:
                payload = json.loads(raw_data)
            except Exception:
                continue
            tool_name = str(payload.get("name") or "")
            state = payload.get("state") or {}
            tool_input = state.get("input") if isinstance(state, dict) else {}
            raw_actions.append(_format_tool_action(tool_name, tool_input or {}))

        recent_actions = _dedupe_recent_actions(raw_actions, limit=3)

        if active:
            current_action = recent_actions[0] if recent_actions else "Working"
        else:
            current_action = "Idle"

        return WorkerSnapshot(
            available=True,
            active=active,
            session_title=str(title or ""),
            current_action=current_action,
            elapsed_seconds=elapsed_seconds,
            recent_actions=recent_actions,
        )
    except Exception as exc:
        return WorkerSnapshot(available=False, error=str(exc))
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass


class OllamaLogTailer:
    def __init__(self, log_path: str | None = None):
        self.log_path = log_path or os.path.join(os.environ.get("LOCALAPPDATA", ""), "Ollama", "server.log")
        self._offset: int | None = None
        self.metrics = LogMetrics()

    def poll(self) -> LogMetrics:
        try:
            # Check if file exists and get its size
            try:
                file_size = os.path.getsize(self.log_path)
            except (OSError, FileNotFoundError):
                # File doesn't exist or isn't readable
                self.metrics.log_available = False
                return self.metrics

            # First poll - seek near EOF (never read entire file from byte 0)
            if self._offset is None:
                start_pos = max(0, file_size - 16384)
            elif file_size < self._offset:
                # File was truncated or rotated, reset to beginning
                start_pos = 0
            elif file_size == self._offset:
                self.metrics.log_available = True
                return self.metrics
            else:
                start_pos = self._offset

            with open(self.log_path, "r", encoding="utf-8", errors="replace") as f:
                f.seek(start_pos)
                content = f.read()
                self._offset = f.tell()

            self.metrics.log_available = True
            for line in content.splitlines():
                if line.strip():
                    self.parse_line(line)

            return self.metrics
        except Exception:
            # If there's any error, mark log as unavailable
            self.metrics.log_available = False
            return self.metrics

    def parse_line(self, line: str) -> None:
        # Pattern 1: slot launch
        if re.search(r'slot launch_slot_.*processing task', line):
            self.metrics.slot_state = "ACTIVE"
        
        # Pattern 2: new prompt
        match = re.search(r'new prompt, n_ctx_slot\s*=\s*(\d+).*task\.n_tokens\s*=\s*(\d+)', line)
        if match:
            self.metrics.n_ctx_slot = int(match.group(1))
            self.metrics.prompt_tokens = int(match.group(2))
        
        # Pattern 3: cached tokens
        match = re.search(r'cached n_tokens\s*=\s*(\d+)', line)
        if match:
            self.metrics.cached_tokens = int(match.group(1))
        
        # Pattern 4: generation tokens and TPS
        match = re.search(r'n_gen\s*=\s*(\d+),\s*tg\s*=\s*([\d.]+)\s*t/s,\s*tg_3s\s*=\s*([\d.]+)\s*t/s', line)
        if match:
            self.metrics.gen_tokens = int(match.group(1))
            self.metrics.gen_tps = float(match.group(2))
            self.metrics.gen_tps_3s = float(match.group(3))
            self.metrics.slot_state = "ACTIVE"
        
        # Pattern 5: prompt eval time
        match = re.search(r'prompt eval time\s*=\s*[\d.]+\s*ms\s*/\s*(\d+)\s*tokens\s*\([^,]+,\s*([\d.]+)\s*tokens per second\)', line)
        if match:
            self.metrics.prompt_eval_tokens = int(match.group(1))
            self.metrics.prompt_eval_tps = float(match.group(2))
        
        # Pattern 6: generation time (non-prompt)
        match = re.search(r'(?<!prompt )eval time\s*=\s*[\d.]+\s*ms\s*/\s*(\d+)\s*tokens\s*\([^,]+,\s*([\d.]+)\s*tokens per second\)', line)
        if match:
            self.metrics.gen_tokens = int(match.group(1))
            self.metrics.gen_tps = float(match.group(2))
        
        # Pattern 7: slot release
        if re.search(r'slot\s+release:.*stop processing:', line):
            self.metrics.slot_state = "IDLE"
        
        # Pattern 8: all slots idle
        if re.search(r'all slots are idle', line):
            self.metrics.slot_state = "IDLE"



class TelemetryCollector:
    """Aggregates Ollama API, incremental log tailing, GPU, RAM, and OpenCode worker collectors."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        log_path: Optional[str] = None,
        opencode_db_path: Optional[str] = None,
    ):
        self.base_url = base_url
        self.tailer = OllamaLogTailer(log_path=log_path)
        self.opencode_db_path = opencode_db_path

    def collect(self) -> TelemetrySnapshot:
        return TelemetrySnapshot(
            timestamp=time.time(),
            ollama=fetch_ollama_snapshot(base_url=self.base_url),
            log=self.tailer.poll(),
            gpu=fetch_gpu_snapshot(),
            ram=fetch_ram_snapshot(),
            worker=fetch_opencode_worker_snapshot(db_path=self.opencode_db_path),
        )
