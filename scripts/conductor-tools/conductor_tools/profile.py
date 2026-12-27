"""Declarative repository profile schema, generic built-in defaults, and strict TOML loader."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from pathlib import Path
import re
import tomllib
from typing import Any, Callable, Mapping, Optional, TypeVar

from conductor_tools.models import ConductorError


def _default_efforts() -> dict[str, str]:
    """Return default reasoning effort levels per supervisor role."""
    return {
        "plan": "high",
        "exec": "high",
        "repair": "high",
        "checkpoint": "medium",
        "review": "xhigh",
    }


def _default_exempt_rules() -> dict[str, ExemptRule]:
    """Return generic, repo-agnostic exempt category defaults."""
    return {
        "docs": ExemptRule(
            commands=("git diff --name-only",),
            commit_prefix="docs",
            instruction="- Verify documentation changes with git diff --name-only (Docs exempt task).",
            diff_extensions=(".md", ".markdown"),
            require_non_empty_diff=True,
        ),
        "infra": ExemptRule(
            commands=(),
            commit_prefix="chore",
            instruction="- Verify infrastructure changes cleanly (Infra exempt task).",
        ),
        "scripts": ExemptRule(
            commands=(),
            commit_prefix="chore",
            instruction="- Verify script changes cleanly (Scripts exempt task).",
        ),
    }


@dataclass(frozen=True, slots=True)
class PlanningProfile:
    """Paths and optional style-guide guardrails for track planning."""

    tracks_dir: str = "conductor/tracks"
    archive_dir: str = "conductor/archive"
    tracks_registry: str = "conductor/tracks.md"
    style_guide_guardrail: Optional[str] = None
    guardrail_extensions: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TypeCheckProfile:
    """Type-checking command and target file extensions."""

    cmd: Optional[str] = None
    extensions: tuple[str, ...] = ()
    check_tokens: tuple[str, ...] = ("type-check", "check-types")


@dataclass(frozen=True, slots=True)
class SuiteConfig:
    """Configuration for a repository test suite runner."""

    name: str
    full_cmd: str
    targeted_cmd: Optional[str] = None
    path_prefixes: tuple[str, ...] = ()
    path_suffixes: tuple[str, ...] = ()
    exclude_suffixes: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    include_in_full_suite: bool = False
    is_python: bool = False


@dataclass(frozen=True, slots=True)
class DomainRule:
    """Rule for classifying a phase into a domain and selecting fallback checks."""

    path_prefixes: tuple[str, ...] = ()
    exact_paths: tuple[str, ...] = ()
    path_substrings: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    fallback_cmds: tuple[str, ...] = ()
    manual_verification_prompt: Optional[str] = None
    priority: int = 0


@dataclass(frozen=True, slots=True)
class ExemptRule:
    """Verification and commit rules for `[exempt: <category>]` tasks."""

    commands: tuple[str, ...] = ()
    commit_prefix: str = "chore"
    instruction: str = ""
    diff_extensions: tuple[str, ...] = ()
    require_non_empty_diff: bool = False


@dataclass(frozen=True, slots=True)
class PathRules:
    """Generic file classification patterns for tests, metadata, code, and logs."""

    test_dirs: tuple[str, ...] = ("tests", "test", "__tests__")
    test_suffixes: tuple[str, ...] = (
        ".test.ts",
        ".test.tsx",
        ".test.js",
        ".test.jsx",
        ".spec.ts",
        ".spec.tsx",
        ".spec.js",
        ".spec.jsx",
        "_test.py",
        "_test.go",
    )
    test_prefixes: tuple[str, ...] = ("test_",)
    metadata_prefixes: tuple[str, ...] = (
        "conductor/",
        ".conductor/",
        ".gemini/",
        ".claude/",
        ".agents/",
    )
    code_prefixes: tuple[str, ...] = ("src/", "lib/", "scripts/", "tests/", "test/")
    code_extensions: tuple[str, ...] = (
        ".py",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".go",
        ".rs",
        ".sql",
        ".css",
        ".html",
    )
    manifest_files: tuple[str, ...] = (
        "pyproject.toml",
        "package.json",
        "tsconfig.json",
        "Cargo.toml",
        "go.mod",
    )
    ephemeral_patterns: tuple[str, ...] = (
        r"^conductor/(?:tracks|archive)/[^/]+/(?:phase-\d+-task-\d+-plan\.md|phase-\d+-review\.md|logs(?:/.*)?)$",
    )
    log_patterns: tuple[str, ...] = (
        r"^conductor/(?:tracks|archive)/[^/]+/logs(?:/.*)?$",
    )


@dataclass(frozen=True, slots=True)
class SupervisorProfile:
    """Verification, commit auditing, and execution timeout settings for the supervisor."""

    static_analysis_prefixes: tuple[str, ...] = ("eslint", "tsc", "ruff", "mypy")
    default_test_cmd: str = "pytest"
    full_suite_keywords: tuple[str, ...] = (
        "full automated",
        "full test suite",
        "full regression",
        "regression test execution",
        "regression verification",
        "type verification",
        "quality gates",
        "repository-wide verification",
    )
    conventional_commit_types: tuple[str, ...] = (
        "feat",
        "fix",
        "test",
        "refactor",
        "perf",
        "style",
        "chore",
        "docs",
        "types",
        "conductor",
    )
    required_note_fields: tuple[str, ...] = ("Task:", "Summary:", "Files:", "Rationale:")
    review_severity_pattern: str = r"^###\s+\[?(Critical|High)(?:\]|(?=$|[\s:]))"
    default_timeout_seconds: float = 1800.0
    default_heartbeat_interval: float = 30.0


@dataclass(frozen=True, slots=True)
class SafetyProfile:
    """Command allowlisting and mutation-filtering rules."""

    command_prefixes: tuple[str, ...] = (
        "npm ",
        "npx ",
        "node ",
        "pytest ",
        "python3",
        "python ",
        "cargo ",
        "go ",
    )
    allowed_verification_tokens: tuple[str, ...] = (
        "pytest",
        "python3 -m unittest",
        "python -m unittest",
        "npm test",
        "npm run test",
        "npm run lint",
        "npm run build",
        "cargo test",
        "go test",
    )
    mutating_cmd_patterns: tuple[str, ...] = ()
    mutating_git_prefixes: tuple[str, ...] = (
        "git add",
        "git commit",
        "git notes",
        "git push",
        "git checkout",
        "git reset",
        "rm ",
    )


@dataclass(frozen=True, slots=True)
class ModelsProfile:
    """Default model family, per-role model families, efforts, and brain directory configuration."""

    family: str = "gemini-helium"
    roles: dict[str, str] = field(default_factory=dict)
    efforts: dict[str, str] = field(default_factory=_default_efforts)
    default_brain_dir: str = "~/.gemini/antigravity-cli/brain"


@dataclass(frozen=True, slots=True)
class RepoProfile:
    """Aggregated repository profile driving strategy, templates, paths, and supervisor gates."""

    planning: PlanningProfile = field(default_factory=PlanningProfile)
    type_check: TypeCheckProfile = field(default_factory=TypeCheckProfile)
    suites: tuple[SuiteConfig, ...] = ()
    domains: dict[str, DomainRule] = field(default_factory=dict)
    exempt: dict[str, ExemptRule] = field(default_factory=_default_exempt_rules)
    paths: PathRules = field(default_factory=PathRules)
    supervisor: SupervisorProfile = field(default_factory=SupervisorProfile)
    safety: SafetyProfile = field(default_factory=SafetyProfile)
    models: ModelsProfile = field(default_factory=ModelsProfile)


_T = TypeVar("_T")
_FieldValidator = Callable[[Any, str], Any]
_FieldSchema = Mapping[str, _FieldValidator]


def _as_table(val: Any, ctx: str) -> dict[str, Any]:
    """Validate that `val` is a TOML table (dict)."""
    if not isinstance(val, dict):
        raise ConductorError(f"Invalid {ctx}: expected table, got {type(val).__name__}")
    return val


def _validate_allowed_keys(raw: dict[str, Any], allowed: frozenset[str], ctx: str) -> None:
    """Reject unknown configuration keys with `ConductorError`."""
    unknown = sorted(set(raw.keys()) - allowed)
    if unknown:
        raise ConductorError(f"Unknown key(s) in {ctx}: {', '.join(unknown)}")


def _as_str(val: Any, ctx: str) -> str:
    """Validate that `val` is a string."""
    if not isinstance(val, str):
        raise ConductorError(f"Invalid {ctx}: expected string, got {type(val).__name__}")
    return val


def _as_nonempty_str(val: Any, ctx: str) -> str:
    """Validate that `val` is a non-empty, non-whitespace string."""
    if not isinstance(val, str) or not val.strip():
        raise ConductorError(f"Invalid {ctx}: expected non-empty string")
    return val


def _as_bool(val: Any, ctx: str) -> bool:
    """Validate that `val` is a boolean."""
    if not isinstance(val, bool):
        raise ConductorError(f"Invalid {ctx}: expected boolean, got {type(val).__name__}")
    return val


def _as_int(val: Any, ctx: str) -> int:
    """Validate that `val` is an integer (excluding booleans)."""
    if not isinstance(val, int) or isinstance(val, bool):
        raise ConductorError(f"Invalid {ctx}: expected integer, got {type(val).__name__}")
    return val


def _as_float(val: Any, ctx: str) -> float:
    """Validate that `val` is an int or float (excluding booleans)."""
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        raise ConductorError(f"Invalid {ctx}: expected number, got {type(val).__name__}")
    return float(val)


def _as_positive_float(val: Any, ctx: str) -> float:
    """Validate that `val` is a finite positive number (excluding booleans)."""
    parsed = _as_float(val, ctx)
    if not math.isfinite(parsed) or parsed <= 0.0:
        raise ConductorError(f"Invalid {ctx}: expected finite number > 0, got {val!r}")
    return parsed


def _as_str_tuple(val: Any, ctx: str) -> tuple[str, ...]:
    """Validate that `val` is a list of strings and convert to a tuple."""
    if not isinstance(val, list) or not all(isinstance(item, str) for item in val):
        raise ConductorError(f"Invalid {ctx}: expected list of strings")
    return tuple(val)


def _compile_regex(pattern: str, ctx: str) -> None:
    """Compile a regex string, raising `ConductorError` if invalid."""
    try:
        re.compile(pattern)
    except re.error as exc:
        raise ConductorError(f"Invalid regex in {ctx}: {pattern!r} ({exc})") from exc


def _as_regex_str(val: Any, ctx: str) -> str:
    """Validate that `val` is a string containing a compilable regex."""
    pattern = _as_str(val, ctx)
    _compile_regex(pattern, ctx)
    return pattern


def _as_regex_tuple(val: Any, ctx: str) -> tuple[str, ...]:
    """Validate that `val` is a list of compilable regex strings."""
    patterns = _as_str_tuple(val, ctx)
    for idx, pat in enumerate(patterns):
        _compile_regex(pat, f"{ctx}[{idx}]")
    return patterns


def _parse_roles(val: Any, ctx: str) -> dict[str, str]:
    """Parse `[models.roles]` per-role model family overrides."""
    raw_roles = _as_table(val, f"[{ctx}]")
    allowed_roles = frozenset(_default_efforts())
    _validate_allowed_keys(raw_roles, allowed_roles, f"[{ctx}]")
    roles: dict[str, str] = {}
    for role, model_family in raw_roles.items():
        role_key = _as_nonempty_str(role, f"{ctx} key")
        roles[role_key] = _as_nonempty_str(model_family, f"{ctx}.{role_key}")
    return roles


def _parse_efforts(val: Any, ctx: str) -> dict[str, str]:
    """Parse `[models.efforts]` overrides onto built-in role effort defaults."""
    raw_efforts = _as_table(val, f"[{ctx}]")
    efforts = _default_efforts()
    _validate_allowed_keys(raw_efforts, frozenset(efforts), f"[{ctx}]")
    for role, effort in raw_efforts.items():
        role_key = _as_nonempty_str(role, f"{ctx} key")
        efforts[role_key] = _as_nonempty_str(effort, f"{ctx}.{role_key}")
    return efforts


def _parse_dataclass(
    cls: type[_T],
    raw: dict[str, Any],
    schema: _FieldSchema,
    *,
    section_ctx: str,
    field_ctx_prefix: str,
    required: tuple[str, ...] = (),
) -> _T:
    """Validate keys against `schema` and instantiate `cls` with parsed fields."""
    _validate_allowed_keys(raw, frozenset(schema), section_ctx)
    for req_key in required:
        if req_key not in raw:
            raise ConductorError(f"Missing required field {field_ctx_prefix}.{req_key}")
    parsed = {
        key: validator(raw[key], f"{field_ctx_prefix}.{key}")
        for key, validator in schema.items()
        if key in raw
    }
    return cls(**parsed)


def _table_section(
    parser: Callable[[dict[str, Any]], _T],
    section_ctx: str,
) -> Callable[[Any], _T]:
    """Wrap a table-based section parser with top-level table validation."""
    def _parse(val: Any) -> _T:
        return parser(_as_table(val, section_ctx))

    return _parse


_PLANNING_SCHEMA: dict[str, _FieldValidator] = {
    "tracks_dir": _as_nonempty_str,
    "archive_dir": _as_nonempty_str,
    "tracks_registry": _as_nonempty_str,
    "style_guide_guardrail": _as_str,
    "guardrail_extensions": _as_str_tuple,
}

_TYPE_CHECK_SCHEMA: dict[str, _FieldValidator] = {
    "cmd": _as_str,
    "extensions": _as_str_tuple,
    "check_tokens": _as_str_tuple,
}

_SUITE_SCHEMA: dict[str, _FieldValidator] = {
    "name": _as_nonempty_str,
    "full_cmd": _as_nonempty_str,
    "targeted_cmd": _as_str,
    "path_prefixes": _as_str_tuple,
    "path_suffixes": _as_str_tuple,
    "exclude_suffixes": _as_str_tuple,
    "keywords": _as_str_tuple,
    "include_in_full_suite": _as_bool,
    "is_python": _as_bool,
}

_DOMAIN_SCHEMA: dict[str, _FieldValidator] = {
    "path_prefixes": _as_str_tuple,
    "exact_paths": _as_str_tuple,
    "path_substrings": _as_str_tuple,
    "keywords": _as_str_tuple,
    "fallback_cmds": _as_str_tuple,
    "manual_verification_prompt": _as_str,
    "priority": _as_int,
}

_EXEMPT_SCHEMA: dict[str, _FieldValidator] = {
    "commands": _as_str_tuple,
    "commit_prefix": _as_nonempty_str,
    "instruction": _as_str,
    "diff_extensions": _as_str_tuple,
    "require_non_empty_diff": _as_bool,
}

_PATHS_SCHEMA: dict[str, _FieldValidator] = {
    "test_dirs": _as_str_tuple,
    "test_suffixes": _as_str_tuple,
    "test_prefixes": _as_str_tuple,
    "metadata_prefixes": _as_str_tuple,
    "code_prefixes": _as_str_tuple,
    "code_extensions": _as_str_tuple,
    "manifest_files": _as_str_tuple,
    "ephemeral_patterns": _as_regex_tuple,
    "log_patterns": _as_regex_tuple,
}

_SUPERVISOR_SCHEMA: dict[str, _FieldValidator] = {
    "static_analysis_prefixes": _as_str_tuple,
    "default_test_cmd": _as_nonempty_str,
    "full_suite_keywords": _as_str_tuple,
    "conventional_commit_types": _as_str_tuple,
    "required_note_fields": _as_str_tuple,
    "review_severity_pattern": _as_regex_str,
    "default_timeout_seconds": _as_positive_float,
    "default_heartbeat_interval": _as_positive_float,
}

_SAFETY_SCHEMA: dict[str, _FieldValidator] = {
    "command_prefixes": _as_str_tuple,
    "allowed_verification_tokens": _as_str_tuple,
    "mutating_cmd_patterns": _as_regex_tuple,
    "mutating_git_prefixes": _as_str_tuple,
}

_MODELS_SCHEMA: dict[str, _FieldValidator] = {
    "family": _as_nonempty_str,
    "roles": _parse_roles,
    "efforts": _parse_efforts,
    "default_brain_dir": _as_nonempty_str,
}


def _parse_planning(raw: dict[str, Any]) -> PlanningProfile:
    """Parse `[planning]` overrides onto `PlanningProfile` defaults."""
    return _parse_dataclass(
        PlanningProfile,
        raw,
        _PLANNING_SCHEMA,
        section_ctx="[planning]",
        field_ctx_prefix="planning",
    )


def _parse_type_check(raw: dict[str, Any]) -> TypeCheckProfile:
    """Parse `[type_check]` overrides onto `TypeCheckProfile` defaults."""
    return _parse_dataclass(
        TypeCheckProfile,
        raw,
        _TYPE_CHECK_SCHEMA,
        section_ctx="[type_check]",
        field_ctx_prefix="type_check",
    )


def _parse_suites(raw_list: Any) -> tuple[SuiteConfig, ...]:
    """Parse `[[suites]]` array of tables."""
    if not isinstance(raw_list, list):
        raise ConductorError(f"Invalid [[suites]]: expected array of tables, got {type(raw_list).__name__}")
    suites: list[SuiteConfig] = []
    for idx, item in enumerate(raw_list):
        ctx = f"suites[{idx}]"
        entry = _as_table(item, ctx)
        suites.append(
            _parse_dataclass(
                SuiteConfig,
                entry,
                _SUITE_SCHEMA,
                section_ctx=ctx,
                field_ctx_prefix=ctx,
                required=("name", "full_cmd"),
            )
        )
    return tuple(suites)


def _parse_domains(raw: dict[str, Any]) -> dict[str, DomainRule]:
    """Parse `[domains.<name>]` rule tables."""
    domains: dict[str, DomainRule] = {}
    for name, val in raw.items():
        if not isinstance(name, str) or not name.strip():
            raise ConductorError("Invalid [domains] key: expected non-empty string")
        ctx = f"[domains.{name}]"
        entry = _as_table(val, ctx)
        domains[name] = _parse_dataclass(
            DomainRule,
            entry,
            _DOMAIN_SCHEMA,
            section_ctx=ctx,
            field_ctx_prefix=ctx,
        )
    return domains


def _parse_exempt(raw: dict[str, Any]) -> dict[str, ExemptRule]:
    """Parse `[exempt.<category>]` rule tables with normalized lowercase keys."""
    exempt: dict[str, ExemptRule] = {}
    for raw_key, val in raw.items():
        if not isinstance(raw_key, str) or not raw_key.strip():
            raise ConductorError("Invalid [exempt] key: expected non-empty string")
        key = raw_key.strip().lower()
        if key in exempt:
            raise ConductorError(f"Duplicate normalized [exempt] category: {key!r}")
        ctx = f"[exempt.{raw_key}]"
        entry = _as_table(val, ctx)
        exempt[key] = _parse_dataclass(
            ExemptRule,
            entry,
            _EXEMPT_SCHEMA,
            section_ctx=ctx,
            field_ctx_prefix=ctx,
        )
    return exempt


def _parse_paths(raw: dict[str, Any]) -> PathRules:
    """Parse `[paths]` overrides and validate regex syntax."""
    return _parse_dataclass(
        PathRules,
        raw,
        _PATHS_SCHEMA,
        section_ctx="[paths]",
        field_ctx_prefix="paths",
    )


def _parse_supervisor(raw: dict[str, Any]) -> SupervisorProfile:
    """Parse `[supervisor]` overrides and validate `review_severity_pattern`."""
    return _parse_dataclass(
        SupervisorProfile,
        raw,
        _SUPERVISOR_SCHEMA,
        section_ctx="[supervisor]",
        field_ctx_prefix="supervisor",
    )


def _parse_safety(raw: dict[str, Any]) -> SafetyProfile:
    """Parse `[safety]` overrides and validate `mutating_cmd_patterns` regexes."""
    return _parse_dataclass(
        SafetyProfile,
        raw,
        _SAFETY_SCHEMA,
        section_ctx="[safety]",
        field_ctx_prefix="safety",
    )


def _parse_models(raw: dict[str, Any]) -> ModelsProfile:
    """Parse `[models]` overrides, merging `[models.efforts]` per role key."""
    return _parse_dataclass(
        ModelsProfile,
        raw,
        _MODELS_SCHEMA,
        section_ctx="[models]",
        field_ctx_prefix="models",
    )


_SECTION_PARSERS: dict[str, Callable[[Any], Any]] = {
    "planning": _table_section(_parse_planning, "[planning]"),
    "type_check": _table_section(_parse_type_check, "[type_check]"),
    "suites": _parse_suites,
    "domains": _table_section(_parse_domains, "[domains]"),
    "exempt": _table_section(_parse_exempt, "[exempt]"),
    "paths": _table_section(_parse_paths, "[paths]"),
    "supervisor": _table_section(_parse_supervisor, "[supervisor]"),
    "safety": _table_section(_parse_safety, "[safety]"),
    "models": _table_section(_parse_models, "[models]"),
}


def load_repo_profile(
    repo_root: Optional[Path] = None,
    profile_path: Optional[Path] = None,
) -> RepoProfile:
    """Load `RepoProfile` from TOML, falling back to generic defaults when unconfigured."""
    if profile_path is not None:
        resolved_path = Path(profile_path)
        if not resolved_path.is_file():
            raise ConductorError(f"Profile file not found: {resolved_path}")
    elif repo_root is not None:
        resolved_path = Path(repo_root) / "conductor" / "profile.toml"
        if not resolved_path.is_file():
            return RepoProfile()
    else:
        return RepoProfile()

    try:
        with resolved_path.open("rb") as fh:
            raw = tomllib.load(fh)
    except (tomllib.TOMLDecodeError, OSError) as exc:
        raise ConductorError(f"Failed to load profile {resolved_path}: {exc}") from exc

    _validate_allowed_keys(raw, frozenset(_SECTION_PARSERS), "profile.toml")
    sections = {
        name: parser(raw[name])
        for name, parser in _SECTION_PARSERS.items()
        if name in raw
    }
    return RepoProfile(**sections)


__all__ = [
    "DomainRule",
    "ExemptRule",
    "ModelsProfile",
    "PathRules",
    "PlanningProfile",
    "RepoProfile",
    "SafetyProfile",
    "SuiteConfig",
    "SupervisorProfile",
    "TypeCheckProfile",
    "load_repo_profile",
]
