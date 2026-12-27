"""Internal POSIX shell command parsing, safety filtering, and classification helpers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import shlex
from typing import Optional, Sequence, Union

from conductor_tools.profile import (
    SafetyProfile,
    SupervisorProfile,
    TypeCheckProfile,
)

ENV_ASSIGNMENT_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.DOTALL)
BLOCKED_ENV_VARS = frozenset(
    {
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "LD_AUDIT",
        "DYLD_INSERT_LIBRARIES",
        "DYLD_LIBRARY_PATH",
        "DYLD_FRAMEWORK_PATH",
        "BASH_ENV",
        "ENV",
        "PYTHONINSPECT",
    }
)


@dataclass(frozen=True, slots=True)
class ParsedCommand:
    """Runnable command segment parsed from a shell verification string."""

    argv: tuple[str, ...]
    env_overrides: dict[str, str]
    cwd: Path


# ---------------------------------------------------------------------------
# Quote-Aware Shell Splitting & Safe Command Parsing
# ---------------------------------------------------------------------------


def _reject_subshell_operator(cmd: str, index: int) -> None:
    """Raise ValueError if `cmd[index]` starts a backtick or `$(...)` subshell operator."""
    ch = cmd[index]
    if ch == "`":
        raise ValueError("Unsupported subshell backtick operator in verification command")
    if ch == "$" and index + 1 < len(cmd) and cmd[index + 1] == "(":
        raise ValueError("Unsupported subshell '$(...)' operator in verification command")


def split_unquoted_and_chains(
    cmd: str,
    *,
    reject_shell_ops: bool = True,
) -> list[str]:
    """Split a shell command on unquoted `&&` operators, honoring quotes, escapes, and comments."""
    segments: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    at_token_boundary = True
    saw_and_operator = False
    i = 0
    n = len(cmd)

    while i < n:
        ch = cmd[i]
        if escaped:
            buf.append(ch)
            escaped = False
            at_token_boundary = False
            i += 1
            continue

        if in_single:
            buf.append(ch)
            if ch == "'":
                in_single = False
            i += 1
            continue

        if ch == "\\":
            buf.append(ch)
            escaped = True
            at_token_boundary = False
            i += 1
            continue

        if in_double:
            if reject_shell_ops:
                _reject_subshell_operator(cmd, i)
            buf.append(ch)
            if ch == '"':
                in_double = False
            i += 1
            continue

        if ch == "'":
            in_single = True
            buf.append(ch)
            at_token_boundary = False
            i += 1
            continue

        if ch == '"':
            in_double = True
            buf.append(ch)
            at_token_boundary = False
            i += 1
            continue

        if ch == "#" and at_token_boundary:
            while i < n and cmd[i] != "\n":
                i += 1
            at_token_boundary = True
            continue

        if ch == "&" and i + 1 < n and cmd[i + 1] == "&":
            seg = "".join(buf).strip()
            if seg:
                segments.append(seg)
            elif reject_shell_ops:
                raise ValueError("Invalid empty command segment before '&&' in verification command")
            buf = []
            at_token_boundary = True
            saw_and_operator = True
            i += 2
            continue

        if reject_shell_ops:
            if ch in ("\n", "\r"):
                raise ValueError("Unsupported newline in verification command")
            _reject_subshell_operator(cmd, i)
            if ch == "|" and i + 1 < n and cmd[i + 1] == "|":
                raise ValueError("Unsupported shell operator '||' in verification command")
            if ch in (";", "|", ">", "<", "&"):
                raise ValueError(f"Unsupported shell operator '{ch}' in verification command")

        buf.append(ch)
        at_token_boundary = ch.isspace()
        i += 1

    tail = "".join(buf).strip()
    if tail:
        segments.append(tail)
    elif saw_and_operator and reject_shell_ops:
        raise ValueError("Trailing '&&' without a following command in verification command")
    return segments


def _split_tokens_with_env_prefix_count(seg: str) -> tuple[list[str], int]:
    """Tokenize a segment and return `(tokens, leading_env_assignment_count)`."""
    try:
        tokens = shlex.split(seg, comments=True)
    except ValueError:
        tokens = seg.strip().split()
    idx = 0
    while idx < len(tokens) and ENV_ASSIGNMENT_RE.match(tokens[idx]):
        idx += 1
    return tokens, idx


def has_leading_env_assignment(seg: str) -> bool:
    """Return True when a command segment starts with one or more `KEY=VALUE` assignments."""
    _, idx = _split_tokens_with_env_prefix_count(seg)
    return idx > 0


def strip_leading_env_assignments(seg: str) -> str:
    """Strip leading `KEY=VALUE` tokens from a command segment for prefix/safety inspection."""
    tokens, idx = _split_tokens_with_env_prefix_count(seg)
    return " ".join(tokens[idx:])


def is_cd_segment(seg: str) -> bool:
    """Return True when a command segment (after any env prefix) invokes `cd`."""
    core = strip_leading_env_assignments(seg)
    return core == "cd" or core.startswith("cd ")


def strip_trailing_cd_segments(segments: Sequence[str]) -> list[str]:
    """Remove dangling trailing `cd` segments from a sequence of `&&` command segments."""
    trimmed = list(segments)
    while trimmed and is_cd_segment(trimmed[-1]):
        trimmed.pop()
    return trimmed


def parse_verification_commands(
    cmd_input: Union[str, Sequence[str]],
    work_dir: Path,
    *,
    check_cd_exists: bool = True,
) -> list[ParsedCommand]:
    """Parse verification commands into runnable `ParsedCommand` entries without `shell=True`."""
    if not isinstance(cmd_input, str):
        argv = tuple(cmd_input)
        if not argv:
            raise ValueError("Empty verification command list")
        return [ParsedCommand(argv=argv, env_overrides={}, cwd=work_dir)]

    segments = split_unquoted_and_chains(cmd_input, reject_shell_ops=True)
    if not segments:
        raise ValueError(f"Empty verification command: {cmd_input!r}")

    repo_root_resolved = work_dir.resolve()
    seg_cwd = repo_root_resolved
    parsed: list[ParsedCommand] = []

    for seg in segments:
        tokens = shlex.split(seg, comments=True)
        if not tokens:
            continue

        env_overrides: dict[str, str] = {}
        idx = 0
        while idx < len(tokens):
            match = ENV_ASSIGNMENT_RE.match(tokens[idx])
            if not match:
                break
            key, val = match.group(1), match.group(2)
            if key in BLOCKED_ENV_VARS or key.startswith(("LD_", "DYLD_")):
                raise ValueError(
                    f"Disallowed environment variable override '{key}' in verification command"
                )
            env_overrides[key] = val
            idx += 1

        remaining = tokens[idx:]
        if not remaining:
            raise ValueError(
                "Verification command segment sets environment variable(s) without an executable"
            )
        if remaining[0] == "export":
            raise ValueError("Unsupported shell builtin 'export' in verification command")

        if remaining[0] == "cd":
            if env_overrides:
                raise ValueError("Environment variable prefixes are not supported on 'cd' segments")
            if (
                len(remaining) != 2
                or not remaining[1]
                or remaining[1].startswith("-")
                or remaining[1].startswith("~")
            ):
                raise ValueError(f"Unsupported 'cd' syntax in verification command: {seg!r}")
            target_dir = (seg_cwd / remaining[1]).resolve()
            if not target_dir.is_relative_to(repo_root_resolved):
                raise ValueError(
                    f"Verification 'cd {remaining[1]}' escapes repository root {repo_root_resolved}"
                )
            if check_cd_exists and not target_dir.is_dir():
                raise ValueError(
                    f"Verification 'cd' target directory does not exist: {target_dir}"
                )
            seg_cwd = target_dir
            continue

        parsed.append(ParsedCommand(argv=tuple(remaining), env_overrides=env_overrides, cwd=seg_cwd))

    if not parsed:
        raise ValueError(f"Verification command has no executable command: {cmd_input!r}")
    return parsed


# ---------------------------------------------------------------------------
# Safety, Idempotency & Static-Analysis Filtering
# ---------------------------------------------------------------------------


def _classify_cd_segment(seg: str) -> Optional[bool]:
    """Return `None` if not a `cd` segment, `True` if valid `cd`, or `False` if env-prefixed."""
    if not is_cd_segment(seg):
        return None
    return not has_leading_env_assignment(seg)


def is_executable_subtask_cmd(
    cmd: str,
    safety: Optional[SafetyProfile] = None,
) -> bool:
    """Return True when `cmd` (after valid `cd` and env prefixes) starts with an allowed prefix."""
    profile = safety if safety is not None else SafetyProfile()
    segments = split_unquoted_and_chains(cmd, reject_shell_ops=False)
    has_executable = False
    for seg in segments:
        cd_valid = _classify_cd_segment(seg)
        if cd_valid is False:
            return False
        if cd_valid:
            continue
        if not has_executable:
            core_seg = strip_leading_env_assignments(seg)
            if not core_seg or not any(
                core_seg.startswith(prefix) for prefix in profile.command_prefixes
            ):
                return False
            has_executable = True
    return has_executable


def filter_idempotent_verification_cmd(
    cmd: str,
    safety: Optional[SafetyProfile] = None,
) -> Optional[str]:
    """Filter a candidate shell command down to idempotent, non-mutating verification gates."""
    if not cmd:
        return None

    profile = safety if safety is not None else SafetyProfile()
    mutating_res = tuple(
        re.compile(pat, re.IGNORECASE) for pat in profile.mutating_cmd_patterns
    )
    mutating_git_prefixes = tuple(p.lower() for p in profile.mutating_git_prefixes)

    segments = split_unquoted_and_chains(cmd, reject_shell_ops=False)
    kept: list[str] = []
    for seg in segments:
        if seg.startswith("! "):
            seg = seg[2:].strip()
        if not seg or seg.startswith("#"):
            continue
        cd_valid = _classify_cd_segment(seg)
        if cd_valid is False:
            return None
        if cd_valid:
            kept.append(seg)
            continue
        core_seg = strip_leading_env_assignments(seg)
        if not core_seg:
            continue
        if any(pat.search(core_seg) for pat in mutating_res):
            continue
        core_lower = core_seg.lower()
        if any(core_lower.startswith(prefix) for prefix in mutating_git_prefixes):
            continue
        if any(token in core_seg for token in profile.allowed_verification_tokens):
            kept.append(seg)

    kept = strip_trailing_cd_segments(kept)
    if not kept:
        return None
    return " && ".join(kept)


def _matches_command_prefix(cmd: str, prefixes: Sequence[str]) -> bool:
    """Return True when `cmd` (minus leading env assignments) matches a prefix on a token boundary."""
    core = strip_leading_env_assignments(cmd).strip().lower()
    if not core:
        return False
    for raw_prefix in prefixes:
        prefix = raw_prefix.strip().lower()
        if prefix and re.match(rf"^{re.escape(prefix)}(?:\s|$)", core):
            return True
    return False


def is_static_analysis_cmd(
    cmd: str,
    supervisor: Optional[SupervisorProfile] = None,
) -> bool:
    """Return True when `cmd` invokes a configured static-analysis or build tool."""
    sup = supervisor if supervisor is not None else SupervisorProfile()
    return _matches_command_prefix(cmd, sup.static_analysis_prefixes)


def strip_static_analysis_segments(
    cmd: str,
    supervisor: Optional[SupervisorProfile] = None,
) -> Optional[str]:
    """Drop static-analysis segments from an `&&`-chained command, returning `None` if empty."""
    sup = supervisor if supervisor is not None else SupervisorProfile()
    segments = split_unquoted_and_chains(cmd, reject_shell_ops=False)
    kept = [seg for seg in segments if not is_static_analysis_cmd(seg, sup)]
    kept = strip_trailing_cd_segments(kept)
    if not kept:
        return None
    return " && ".join(kept)


def is_type_check_cmd(
    cmd: str,
    type_check: Optional[TypeCheckProfile] = None,
) -> bool:
    """Return True when `cmd` invokes the configured type-checking command."""
    tc = type_check if type_check is not None else TypeCheckProfile()
    if not tc.cmd or not tc.cmd.strip():
        return False
    return _matches_command_prefix(cmd, (tc.cmd,))


__all__ = [
    "BLOCKED_ENV_VARS",
    "ENV_ASSIGNMENT_RE",
    "ParsedCommand",
    "filter_idempotent_verification_cmd",
    "has_leading_env_assignment",
    "is_cd_segment",
    "is_executable_subtask_cmd",
    "is_static_analysis_cmd",
    "is_type_check_cmd",
    "parse_verification_commands",
    "split_unquoted_and_chains",
    "strip_leading_env_assignments",
    "strip_static_analysis_segments",
    "strip_trailing_cd_segments",
]
