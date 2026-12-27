"""Dual-stream logging, NDJSON telemetry parsing, and brain snapshotting for `conductor_tools`."""

from __future__ import annotations

from collections.abc import Mapping, Set as AbstractSet
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any, Optional, TextIO, Union

from conductor_tools.models import TurnStreamConfig

# --- Constants ---

DEFAULT_HEARTBEAT_INTERVAL: float = 30.0
DEFAULT_BRAIN_DIR: Path = Path.home() / ".gemini" / "antigravity-cli" / "brain"
BRAIN_DIR_ENV_VAR: str = "CONDUCTOR_BRAIN_DIR"

_STDOUT_LOCK: threading.Lock = threading.Lock()
_AGY_TELEMETRY_LINE_RE: re.Pattern[str] = re.compile(r"^\[\d{2}:\d{2}:\d{2}\] \[agy(?::stderr)?\] ")
_TOOL_PARAM_PRIORITY_KEYS: tuple[str, ...] = (
    "CommandLine", "Path", "TargetFile", "AbsolutePath",
    "DirectoryPath", "SearchPath", "Query", "Pattern", "Url", "toolSummary",
)


# --- Formatting & Log Helpers ---


def _parse_json_object(line: str) -> Optional[dict[str, Any]]:
    stripped = line.strip()
    if not stripped.startswith("{"):
        return None
    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def _safe_mtime(path: Path) -> Optional[float]:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def format_duration(seconds: float) -> str:
    """Format elapsed seconds into compact human-readable duration strings."""
    mins, secs = divmod(max(0, int(seconds)), 60)
    if mins == 0:
        return f"{secs}s"
    hours, mins = divmod(mins, 60)
    return f"{mins}m{secs:02d}s" if hours == 0 else f"{hours}h{mins:02d}m{secs:02d}s"


def summarize_tool_params(params: Any, max_len: int = 72) -> str:
    """Extract a concise, whitespace-normalized summary from a tool parameters dict."""
    if not isinstance(params, dict) or not params:
        return ""
    val = next((params[k] for k in _TOOL_PARAM_PRIORITY_KEYS if params.get(k) is not None), None)
    if val is None:
        val = next((v for v in params.values() if isinstance(v, (str, int, float, bool))), None)
    if val is None:
        return ""
    text = re.sub(r"\s+", " ", str(val)).strip()
    if len(text) > max_len:
        return (text[: max_len - 3] + "...") if max_len >= 3 else text[: max(0, max_len)]
    return text


def open_turn_log(log_path: Optional[Union[Path, str]]) -> Optional[TextIO]:
    """Open a per-turn log file in UTF-8 append mode, creating parent dirs if needed."""
    if log_path is None:
        return None
    target = Path(log_path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        return open(target, "a", encoding="utf-8")
    except OSError:
        return None


# --- Dual-Stream Logger ---


class DualLogger:
    """Thread-safe terminal and unredacted file logger for Conductor runner output."""

    def __init__(
        self, log_file: Optional[Union[Path, str]] = None,
        stdout_stream: Optional[TextIO] = None, stderr_stream: Optional[TextIO] = None,
    ) -> None:
        self._log_file: Optional[Path] = None
        self.log_file = log_file
        self._stdout_stream, self._stderr_stream = stdout_stream, stderr_stream
        self._lock = threading.Lock()

    @property
    def log_file(self) -> Optional[Path]:
        return self._log_file

    @log_file.setter
    def log_file(self, value: Optional[Union[Path, str]]) -> None:
        self._log_file = Path(value) if value is not None else None

    def _write_stream(self, stream: TextIO, text: str) -> None:
        with _STDOUT_LOCK:
            stream.write(text)
            stream.flush()

    def write_stdout(self, text: str) -> None:
        self._write_stream(self._stdout_stream if self._stdout_stream is not None else sys.stdout, text)

    def write_stderr(self, text: str) -> None:
        self._write_stream(self._stderr_stream if self._stderr_stream is not None else sys.stderr, text)

    def _append_file(self, text: str) -> None:
        target = self._log_file
        if target is None:
            return
        with self._lock:
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                with open(target, "a", encoding="utf-8") as fh:
                    fh.write(text)
                    fh.flush()
            except OSError:
                pass

    @staticmethod
    def format_status(message: str) -> str:
        return f"[conductor-auto] [{time.strftime('%H:%M:%S')}] {message}\n"

    def log_banner(self, title: str, subtitle: Optional[str] = None) -> None:
        ts, border = time.strftime("%H:%M:%S"), "=" * 72
        lines = [f"\n{border}", f"  [{ts}] {title}"]
        if subtitle:
            lines.append(f"  {subtitle}")
        lines.append(f"{border}\n")
        banner = "\n".join(lines)
        self.write_stdout(banner)
        self._append_file(banner)

    def log_status(self, message: str) -> None:
        line = self.format_status(message)
        self.write_stdout(line)
        self._append_file(line)

    def log_error(self, message: str) -> None:
        line = f"[conductor-auto] [{time.strftime('%H:%M:%S')}] ERROR: {message}\n"
        self.write_stderr(line)
        self._append_file(line)

    def write_raw(self, chunk: str, to_stdout: bool = False) -> None:
        self._append_file(chunk)
        if to_stdout:
            self.write_stdout(chunk)


# --- NDJSON Stream Tracker ---


class _StreamJsonTracker:
    """Incremental parser for `agy --output-format stream-json` NDJSON events."""

    _KNOWN_EVENTS: frozenset[str] = frozenset({"init", "step_update", "result", "error"})

    def __init__(self) -> None:
        self.saw_stream_json: bool = False
        self.conversation_id: Optional[str] = None
        self.final_response: Optional[str] = None
        self.text_deltas: list[str] = []
        self.last_activity: str = "starting"
        self._init_logged: bool = False

    def process_line(self, line: str) -> list[str]:
        """Parse one stdout line and return human-readable terminal lines to emit."""
        payload = _parse_json_object(line)
        if payload is None or payload.get("event") not in self._KNOWN_EVENTS:
            return [line]

        self.saw_stream_json = True
        ts, event = time.strftime("%H:%M:%S"), payload["event"]
        if event == "init":
            if payload.get("conversation_id"):
                self.conversation_id = str(payload["conversation_id"])
            init_info = payload.get("init")
            model = init_info.get("model", "unknown") if isinstance(init_info, dict) else "unknown"
            self.last_activity = "initialized"
            if self._init_logged:
                return []
            self._init_logged = True
            return [f"[{ts}] [agy] Session initialized (conversation: {self.conversation_id or 'unknown'}, model: {model})\n"]
        if event == "step_update":
            return self._handle_step_update(payload, ts)
        if event == "result":
            return self._handle_result(payload, ts)
        self.last_activity = "error"
        err_msg = payload.get("message") or payload.get("error") or line.strip()
        return [f"[{ts}] [agy] error: {err_msg}\n"]

    def _handle_step_update(self, payload: dict[str, Any], ts: str) -> list[str]:
        raw_su = payload.get("step_update")
        if raw_su is not None and not isinstance(raw_su, dict):
            return []
        su: dict[str, Any] = raw_su if isinstance(raw_su, dict) else {}
        step_type, state = su.get("step_type"), su.get("state")

        if step_type == "tool":
            tool_dict = su["tool_info"] if isinstance(su.get("tool_info"), dict) else {}
            tool_name = su.get("tool_name") or tool_dict.get("name") or "tool"
            if state == "ACTIVE":
                summary = summarize_tool_params(tool_dict.get("parameters"))
                self.last_activity = f"tool:{tool_name}"
                return [f"[{ts}] [agy] -> tool: {tool_name}{f' ({summary})' if summary else ''}\n"]
            if state == "DONE":
                dur = su.get("duration_seconds")
                self.last_activity = f"tool:{tool_name}:done"
                return [f"[{ts}] [agy] <- tool: {tool_name} done{f' ({dur:.1f}s)' if _is_num(dur) else ''}\n"]
            return []

        if step_type == "agent_response":
            delta = su.get("text_delta")
            if isinstance(delta, str) and delta:
                self.text_deltas.append(delta)
            if state == "ACTIVE":
                self.last_activity = "responding"
                return []
            if state == "DONE":
                self.last_activity = "responded"
                parts: list[str] = []
                if _is_num(su.get("duration_seconds")):
                    parts.append(f"{su['duration_seconds']:.1f}s")
                usage = su.get("usage")
                if isinstance(usage, dict) and _is_int(usage.get("total_tokens")):
                    parts.append(f"{usage['total_tokens']} tokens")
                if not parts:
                    return []
                idx = su.get("step_index")
                return [f"[{ts}] [agy] {f'step {idx}' if idx is not None else 'step'}: agent_response ({', '.join(parts)})\n"]
            return []

        if state == "DONE" and step_type:
            self.last_activity = str(step_type)
        return []

    def _handle_result(self, payload: dict[str, Any], ts: str) -> list[str]:
        raw_res = payload.get("result")
        if raw_res is not None and not isinstance(raw_res, dict):
            return []
        res: dict[str, Any] = raw_res if isinstance(raw_res, dict) else {}
        if not self.conversation_id:
            cid = res.get("conversation_id") or payload.get("conversation_id")
            if cid:
                self.conversation_id = str(cid)

        status = res.get("status", "DONE")
        meta = [str(status)]
        if _is_num(res.get("duration_seconds")):
            meta.append(f"{res['duration_seconds']:.1f}s")
        if _is_int(res.get("num_turns")):
            meta.append(f"turns={res['num_turns']}")
        usage = res.get("usage")
        if isinstance(usage, dict) and _is_int(usage.get("total_tokens")):
            meta.append(f"tokens={usage['total_tokens']}")

        self.last_activity = f"finished:{status}"
        lines = [f"[{ts}] [agy] Turn finished ({', '.join(meta)})\n"]
        response = res.get("response")
        if isinstance(response, str):
            self.final_response = response
            if response:
                lines.append(response if response.endswith("\n") else f"{response}\n")
        return lines

    def get_clean_stdout(self, raw_stdout: str) -> str:
        """Return extracted assistant text when stream-json was observed, else raw stdout."""
        if not self.saw_stream_json:
            return raw_stdout
        if self.final_response:
            return self.final_response
        if self.text_deltas:
            return "".join(self.text_deltas)
        return self.final_response if self.final_response is not None else raw_stdout


# --- Turn Output Sink ---


class _TurnOutputSink:
    """Thread-safe router for turn stdout/stderr, per-turn logs, and heartbeats."""

    def __init__(
        self, log_handle: Optional[TextIO], logger: Optional[DualLogger], tracker: _StreamJsonTracker,
    ) -> None:
        self._log_handle, self._log_lock, self._logger, self.tracker = log_handle, threading.Lock(), logger, tracker

    def write_log(self, text: str) -> None:
        if self._log_handle is None:
            return
        with self._log_lock:
            self._log_handle.write(text)
            self._log_handle.flush()

    def emit_terminal(self, text: str) -> None:
        if self._logger is not None:
            if _AGY_TELEMETRY_LINE_RE.match(text):
                self._logger.write_raw(text, to_stdout=True)
            else:
                self._logger.write_stdout(text)
            return
        with _STDOUT_LOCK:
            sys.stdout.write(text)
            sys.stdout.flush()

    def emit_stdout_line(self, line: str, stdout_chunks: list[str]) -> None:
        stdout_chunks.append(line)
        self.write_log(line)
        for out_line in self.tracker.process_line(line):
            self.emit_terminal(out_line)

    def emit_stderr_line(self, err_line: str, stderr_chunks: list[str]) -> None:
        stderr_chunks.append(err_line)
        self.write_log(f"[STDERR] {err_line}")
        if stripped_err := err_line.rstrip("\r\n"):
            self.emit_terminal(f"[{time.strftime('%H:%M:%S')}] [agy:stderr] {stripped_err}\n")

    def emit_heartbeat(self, pid: int, elapsed: float, timeout: float) -> None:
        msg = f"Still running (pid={pid}, elapsed={format_duration(elapsed)}/{format_duration(timeout)}, state={self.tracker.last_activity})"
        if self._logger is not None:
            self._logger.log_status(msg)
        else:
            self.emit_terminal(DualLogger.format_status(msg))


# --- Conversation ID & Brain Snapshotting ---


def extract_conversation_id_from_log(
    log_path: Optional[Union[Path, str]],
    *,
    start_offset: int = 0,
) -> Optional[str]:
    """Extract a conversation_id from an NDJSON turn log, preferring `init` over `result`."""
    if log_path is None:
        return None
    target = Path(log_path)
    if not target.exists() or not target.is_file():
        return None
    result_cid: Optional[str] = None
    try:
        offset = max(0, int(start_offset))
        file_size = target.stat().st_size
        if offset > file_size:
            offset = 0
        with open(target, "rb") as fh:
            if offset:
                fh.seek(offset)
            for raw_line in fh:
                payload = _parse_json_object(raw_line.decode("utf-8", errors="replace"))
                if payload is None:
                    continue
                event = payload.get("event")
                if event == "init" and payload.get("conversation_id"):
                    return str(payload["conversation_id"])
                if event == "result":
                    res = payload.get("result")
                    cid = (res.get("conversation_id") if isinstance(res, dict) else None) or payload.get("conversation_id")
                    if cid:
                        result_cid = str(cid)
    except OSError:
        return None
    return result_cid


def _coerce_non_empty_path(value: Optional[Union[Path, str]]) -> Optional[Path]:
    if value is None:
        return None
    if isinstance(value, Path):
        return value.expanduser()
    trimmed = value.strip()
    return Path(trimmed).expanduser() if trimmed else None


def resolve_brain_dir(
    brain_dir: Optional[Union[Path, str]] = None, env: Optional[Mapping[str, str]] = None,
    default_brain_dir: Optional[Union[Path, str]] = None,
) -> Path:
    """Resolve brain dir honoring explicit arg > CONDUCTOR_BRAIN_DIR > default > built-in."""
    env_map = env if env is not None else os.environ
    for raw in (brain_dir, env_map.get(BRAIN_DIR_ENV_VAR), default_brain_dir):
        if (resolved := _coerce_non_empty_path(raw)) is not None:
            return resolved
    return DEFAULT_BRAIN_DIR


def snapshot_brain_dirs(
    brain_dir: Optional[Union[Path, str]] = None, env: Optional[Mapping[str, str]] = None,
    default_brain_dir: Optional[Union[Path, str]] = None,
) -> set[str]:
    """Return subdirectory names currently present in the resolved brain directory."""
    target = resolve_brain_dir(brain_dir=brain_dir, env=env, default_brain_dir=default_brain_dir)
    if not target.is_dir():
        return set()
    try:
        return {entry.name for entry in target.iterdir() if entry.is_dir()}
    except OSError:
        return set()


def capture_conversation_id(
    before_dirs: AbstractSet[str], brain_dir: Optional[Union[Path, str]] = None,
    min_mtime: Optional[float] = None, env: Optional[Mapping[str, str]] = None,
    default_brain_dir: Optional[Union[Path, str]] = None,
) -> Optional[str]:
    """Identify the conversation directory created or updated during a headless turn."""
    target = resolve_brain_dir(brain_dir=brain_dir, env=env, default_brain_dir=default_brain_dir)
    if not target.is_dir():
        return None

    if new_dirs := snapshot_brain_dirs(brain_dir=target) - set(before_dirs):
        candidates = [(m, name) for name in new_dirs if (m := _safe_mtime(target / name)) is not None]
        if candidates:
            recent = [c for c in candidates if min_mtime is None or c[0] >= min_mtime]
            return max(recent or candidates, key=lambda item: item[0])[1]

    try:
        entries = [e for e in target.iterdir() if e.is_dir()]
    except OSError:
        return None
    transcript_candidates = [
        (mtime, entry.name)
        for entry in entries
        for rel in (entry / ".system_generated" / "logs" / "transcript.jsonl", entry / "transcript.jsonl")
        if rel.is_file() and (mtime := _safe_mtime(rel)) is not None
        and (min_mtime is None or mtime >= min_mtime)
    ]
    return max(transcript_candidates, key=lambda item: item[0])[1] if transcript_candidates else None


__all__ = [
    "BRAIN_DIR_ENV_VAR", "DEFAULT_BRAIN_DIR", "DEFAULT_HEARTBEAT_INTERVAL",
    "DualLogger", "TurnStreamConfig", "_AGY_TELEMETRY_LINE_RE", "_STDOUT_LOCK",
    "_StreamJsonTracker", "_TurnOutputSink", "capture_conversation_id",
    "extract_conversation_id_from_log", "format_duration", "open_turn_log",
    "resolve_brain_dir", "snapshot_brain_dirs", "summarize_tool_params",
]
