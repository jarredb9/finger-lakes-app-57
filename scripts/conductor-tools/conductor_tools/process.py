"""Subprocess execution adapter, CLI command assembly, and 4-tier model matrix for `conductor_tools`."""

from __future__ import annotations

import codecs
from collections.abc import Mapping, Sequence
import math
import os
from pathlib import Path
import select
import signal
import subprocess
import threading
import time
from typing import Any, Optional, Union

from conductor_tools.models import ProcessExecutionError, TurnStreamConfig
from conductor_tools.profile import RepoProfile
from conductor_tools.streaming import (
    DEFAULT_HEARTBEAT_INTERVAL, DualLogger, _StreamJsonTracker, _TurnOutputSink, open_turn_log,
)

# --- Constants ---

DEFAULT_MODEL_FAMILY: str = "gemini-helium"
ROLE_EFFORT_MAP: dict[str, str] = {
    "plan": "high",
    "exec": "high",
    "repair": "high",
    "checkpoint": "medium",
    "review": "xhigh",
}
DEFAULT_PLAN_MODEL: str = f"{DEFAULT_MODEL_FAMILY}-{ROLE_EFFORT_MAP['plan']}"
DEFAULT_EXEC_MODEL: str = f"{DEFAULT_MODEL_FAMILY}-{ROLE_EFFORT_MAP['exec']}"
DEFAULT_REPAIR_MODEL: str = f"{DEFAULT_MODEL_FAMILY}-{ROLE_EFFORT_MAP['repair']}"
DEFAULT_CHECKPOINT_MODEL: str = f"{DEFAULT_MODEL_FAMILY}-{ROLE_EFFORT_MAP['checkpoint']}"
DEFAULT_REVIEW_MODEL: str = f"{DEFAULT_MODEL_FAMILY}-{ROLE_EFFORT_MAP['review']}"
_TIMEOUT_UNIT_MULTIPLIERS: dict[str, float] = {"s": 1.0, "m": 60.0, "h": 3600.0}


# --- CLI Command & Formatting Helpers ---


def _clean_str(value: Any) -> Optional[str]:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    return None


def build_agy_command(
    mode: str, model: str, prompt: str = "", extra_flags: Optional[Sequence[str]] = None,
    output_format: Optional[str] = None, print_timeout: Optional[str] = None,
    effort: Optional[str] = None,
) -> list[str]:
    """Assemble an `agy` CLI command with all flags ordered strictly before `--print`."""
    cmd = ["agy", "--mode", mode, "--model", model, "--dangerously-skip-permissions"]
    clean_effort = _clean_str(effort)
    if clean_effort:
        cmd.extend(["--effort", clean_effort])
    if output_format:
        cmd.extend(["--output-format", output_format])
    if print_timeout:
        cmd.extend(["--print-timeout", print_timeout])
    if extra_flags:
        cmd.extend(extra_flags)
    cmd.extend(["--print", prompt])
    return cmd


def parse_timeout(timeout_val: Union[str, float, int]) -> float:
    """Parse a timeout value (numeric or `<num>[s|m|h]`) into finite seconds."""
    if isinstance(timeout_val, bool):
        raise ValueError(f"Invalid timeout boolean: {timeout_val!r}")
    if isinstance(timeout_val, (int, float)):
        result = float(timeout_val)
    elif isinstance(timeout_val, str):
        val_str = timeout_val.strip().lower()
        if not val_str:
            raise ValueError("Timeout string cannot be empty")
        multiplier = _TIMEOUT_UNIT_MULTIPLIERS.get(val_str[-1])
        if multiplier is not None:
            num_part = val_str[:-1].strip()
            if not num_part:
                raise ValueError(f"Missing numeric value in timeout: {timeout_val!r}")
            result = float(num_part) * multiplier
        else:
            result = float(val_str)
    else:
        raise ValueError(f"Unsupported timeout type: {type(timeout_val).__name__}")
    if not math.isfinite(result):
        raise ValueError(f"Timeout must be finite: {timeout_val!r}")
    return result


def format_resume_command(conv_id: Optional[str], phase_num: int) -> str:
    """Format an interactive `agy --conversation` command to apply phase review suggestions."""
    cid = _clean_str(conv_id) or "<conversation-id>"
    return f'agy --conversation {cid} "Apply the review suggestions from phase-{phase_num}-review.md"'


# --- Model Matrix Resolution ---


def resolve_model_config(
    args: Optional[Any] = None, env: Optional[Mapping[str, str]] = None, profile: Optional[RepoProfile] = None,
) -> dict[str, str]:
    """Resolve model assignments using 5-tier precedence (CLI role > env role > family override > profile roles > profile family)."""
    env_map = os.environ if env is None else env
    models_cfg = profile.models if profile is not None else None
    family_override = (
        (_clean_str(getattr(args, "model_family", None)) if args is not None else None)
        or _clean_str(env_map.get("CONDUCTOR_MODEL_FAMILY"))
    )
    family = (
        family_override
        or (_clean_str(models_cfg.family) if models_cfg is not None else None)
        or DEFAULT_MODEL_FAMILY
    )

    resolved: dict[str, str] = {"family": family}
    for role, default_effort in ROLE_EFFORT_MAP.items():
        effort = (_clean_str(models_cfg.efforts.get(role)) if models_cfg is not None else None) or default_effort
        cli_val = _clean_str(getattr(args, f"{role}_model", None)) if args is not None else None
        env_val = _clean_str(env_map.get(f"CONDUCTOR_{role.upper()}_MODEL"))
        role_family = (
            family_override
            or (_clean_str(models_cfg.roles.get(role)) if models_cfg is not None else None)
            or family
        )
        resolved[role] = cli_val or env_val or f"{role_family}-{effort}"
    return resolved


# --- Process Group Control & Stream Draining ---


def _terminate_process_group(
    pid: int, proc: Optional[subprocess.Popen[Any]] = None, grace_seconds: float = 2.0,
) -> None:
    """Send SIGTERM to a process group, escalating to SIGKILL if `proc` fails to exit in time."""
    try:
        pgid = os.getpgid(pid)
    except (ProcessLookupError, OSError):
        pgid = pid
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, OSError):
        return
    if proc is not None:
        try:
            proc.wait(timeout=grace_seconds)
        except Exception:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except (ProcessLookupError, OSError):
                pass
            try:
                proc.wait(timeout=1.0)
            except Exception:
                pass


def _has_real_fd(stream_obj: Any) -> bool:
    """Return True if `stream_obj` exposes a non-negative integer OS file descriptor."""
    if stream_obj is None or not hasattr(stream_obj, "fileno"):
        return False
    try:
        fd = stream_obj.fileno()
    except Exception:
        return False
    return isinstance(fd, int) and not isinstance(fd, bool) and fd >= 0


def _enforce_deadline(proc: subprocess.Popen[Any], deadline: float, timeout: float) -> float:
    """Return remaining seconds before `deadline`, or terminate process group and raise."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        _terminate_process_group(proc.pid, proc)
        raise ProcessExecutionError(f"Turn timed out after {timeout}s")
    return remaining


def _drain_stdout_select(
    proc: subprocess.Popen[Any], sink: _TurnOutputSink, stdout_chunks: list[str],
    start_time: float, timeout: float, heartbeat_interval: float,
) -> None:
    """Drain a real stdout pipe using `select()` with incremental UTF-8 decoding and heartbeats."""
    if proc.stdout is None:
        return
    fd, deadline = proc.stdout.fileno(), start_time + timeout
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    hb_active = bool(heartbeat_interval and heartbeat_interval > 0)
    pending_line, eof = "", False

    while not eof:
        remaining = _enforce_deadline(proc, deadline, timeout)
        wait_slice = min(remaining, heartbeat_interval) if hb_active else remaining
        ready, _, _ = select.select([fd], [], [], wait_slice)
        if not ready:
            _enforce_deadline(proc, deadline, timeout)
            if hb_active:
                sink.emit_heartbeat(proc.pid, time.monotonic() - start_time, timeout)
            continue

        raw_chunk = os.read(fd, 4096)
        if not raw_chunk:
            eof = True
            decoded = decoder.decode(b"", final=True)
        else:
            decoded = decoder.decode(raw_chunk, final=False)

        pending_line += decoded
        parts = pending_line.split("\n")
        for part in parts[:-1]:
            sink.emit_stdout_line(f"{part}\n", stdout_chunks)
        pending_line = parts[-1]
        if eof and pending_line:
            sink.emit_stdout_line(pending_line, stdout_chunks)
            pending_line = ""
        _enforce_deadline(proc, deadline, timeout)


def _drain_stdout_readline(
    proc: subprocess.Popen[Any], sink: _TurnOutputSink, stdout_chunks: list[str],
    deadline: float, timeout: float,
) -> None:
    """Fallback stdout drainer for synthetic/in-memory streams without an OS file descriptor."""
    if proc.stdout is None:
        return
    while True:
        _enforce_deadline(proc, deadline, timeout)
        line = proc.stdout.readline()
        if line == "":
            break
        sink.emit_stdout_line(line, stdout_chunks)
        _enforce_deadline(proc, deadline, timeout)


# --- Subprocess Execution ---


def _close_quietly(handle: Any) -> None:
    if handle is None:
        return
    try:
        handle.close()
    except Exception:
        pass


def _stream_agy_process(
    proc: subprocess.Popen[Any], prompt: str, mode: str, model: str, timeout: float,
    effective_log_file: Optional[Union[Path, str]], logger: Optional[DualLogger],
    heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL,
) -> tuple[int, str, str]:
    """Stream stdout/stderr from a running `agy` subprocess into the sink and turn log."""
    start_time = time.monotonic()
    deadline = start_time + timeout
    log_handle = open_turn_log(effective_log_file)
    tracker = _StreamJsonTracker()
    sink = _TurnOutputSink(log_handle=log_handle, logger=logger, tracker=tracker)
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []
    stderr_thread: Optional[threading.Thread] = None

    try:
        sink.write_log(f"=== AGY TURN [{mode}] [{model}] ===\nPROMPT:\n{prompt}\nSTDOUT:\n")
        if proc.stderr is not None and _has_real_fd(proc.stderr):
            def _drain_stderr() -> None:
                try:
                    for err_line in proc.stderr:
                        sink.emit_stderr_line(err_line, stderr_chunks)
                except Exception:
                    pass
            stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
            stderr_thread.start()

        if proc.stdout is not None:
            if _has_real_fd(proc.stdout):
                _drain_stdout_select(proc, sink, stdout_chunks, start_time, timeout, heartbeat_interval)
            else:
                _drain_stdout_readline(proc, sink, stdout_chunks, deadline, timeout)

        try:
            wait_rc = proc.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            _terminate_process_group(proc.pid, proc)
            raise ProcessExecutionError(f"Turn timed out after {timeout}s") from None

        if stderr_thread is not None:
            stderr_thread.join(timeout=2.0)
        elif proc.stderr is not None:
            try:
                rem_err = proc.stderr.read()
            except Exception:
                rem_err = ""
            for err_line in (rem_err or "").splitlines(keepends=True):
                sink.emit_stderr_line(err_line, stderr_chunks)

        rc = proc.returncode if proc.returncode is not None else wait_rc
        stderr_text = "".join(stderr_chunks)
        sink.write_log(f"\nSTDERR:\n{stderr_text}\nEXIT CODE: {rc}\n\n")
        return rc, tracker.get_clean_stdout("".join(stdout_chunks)), stderr_text
    except KeyboardInterrupt:
        _terminate_process_group(proc.pid, proc)
        raise
    finally:
        if stderr_thread is not None and stderr_thread.is_alive():
            stderr_thread.join(timeout=0.5)
        _close_quietly(proc.stdout)
        _close_quietly(proc.stderr)
        _close_quietly(log_handle)


def run_agy_turn(
    prompt: str, mode: str = "plan", model: str = DEFAULT_PLAN_MODEL, timeout: float = 900.0,
    cwd: Optional[Union[Path, str]] = None, log_file: Optional[Union[Path, str]] = None,
    output_format: Optional[str] = None, stream_config: Optional[TurnStreamConfig] = None,
    effort: Optional[str] = None,
) -> tuple[int, str, str]:
    """Execute a headless `agy` turn in streaming or buffered mode and return `(rc, stdout, stderr)`."""
    resolved_cfg = stream_config or TurnStreamConfig()
    effective_output_format = (
        output_format if output_format is not None else ("stream-json" if resolved_cfg.stream else None)
    )
    print_timeout_arg = f"{int(math.ceil(timeout))}s" if timeout and timeout > 0 else None
    cmd = build_agy_command(
        mode=mode, model=model, prompt=prompt,
        output_format=effective_output_format, print_timeout=print_timeout_arg,
        effort=effort,
    )
    work_dir = Path(cwd) if cwd is not None else Path.cwd()
    effective_log_file: Optional[Path] = (
        Path(log_file) if log_file is not None else (
            Path(resolved_cfg.logger.log_file)
            if resolved_cfg.logger is not None and resolved_cfg.logger.log_file is not None else None
        )
    )

    try:
        proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, cwd=work_dir, start_new_session=True,
        )
    except OSError as exc:
        raise ProcessExecutionError(f"Failed to launch agy subprocess: {exc}") from exc

    if resolved_cfg.stream:
        if resolved_cfg.logger is not None and effective_log_file is not None:
            resolved_cfg.logger.log_status(f"Turn started (pid={proc.pid}, log={effective_log_file})")
        return _stream_agy_process(
            proc, prompt, mode, model, timeout,
            effective_log_file, resolved_cfg.logger, resolved_cfg.heartbeat_interval,
        )

    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _terminate_process_group(proc.pid, proc)
        raise ProcessExecutionError(f"Turn timed out after {timeout}s") from None
    except KeyboardInterrupt:
        _terminate_process_group(proc.pid, proc)
        raise
    finally:
        _close_quietly(proc.stdout)
        _close_quietly(proc.stderr)

    if effective_log_file is not None:
        log_handle = open_turn_log(effective_log_file)
        try:
            if log_handle is not None:
                log_handle.write(
                    f"=== AGY TURN [{mode}] [{model}] ===\nPROMPT:\n{prompt}\n"
                    f"STDOUT:\n{stdout}\nSTDERR:\n{stderr}\nEXIT CODE: {proc.returncode}\n\n"
                )
                log_handle.flush()
        finally:
            _close_quietly(log_handle)

    return proc.returncode, stdout, stderr


__all__ = [
    "DEFAULT_CHECKPOINT_MODEL", "DEFAULT_EXEC_MODEL", "DEFAULT_HEARTBEAT_INTERVAL",
    "DEFAULT_MODEL_FAMILY", "DEFAULT_PLAN_MODEL", "DEFAULT_REPAIR_MODEL", "DEFAULT_REVIEW_MODEL",
    "DualLogger", "ProcessExecutionError", "ROLE_EFFORT_MAP", "TurnStreamConfig",
    "_TurnOutputSink", "_drain_stdout_readline", "_drain_stdout_select",
    "_enforce_deadline", "_has_real_fd", "_stream_agy_process",
    "_terminate_process_group", "build_agy_command", "format_resume_command",
    "parse_timeout", "resolve_model_config", "run_agy_turn",
]
