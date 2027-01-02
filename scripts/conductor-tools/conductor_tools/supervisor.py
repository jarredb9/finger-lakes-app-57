"""Post-turn supervisor verification gates driven by `RepoProfile` and in-process seams."""

from __future__ import annotations

import ast
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Final, Optional, Sequence, Union
from urllib.parse import unquote, urlparse

from conductor_tools.git_scope import (
    audit_git_commit_and_notes,
    check_working_tree_cleanliness,
    get_diff_name_only,
    git_add_and_commit,
    is_ephemeral_supervisor_path,
    is_supervisor_log_path,
    normalize_repo_path,
    resolve_track_dir,
    verify_checkpoint_commit_and_notes,
)
from conductor_tools.models import (
    ConductorError,
    GitTreeDirtyError,
    PlanInvariantError,
    ProcessExecutionError,
    PromptMode,
    SupervisorInvariantError,
    TaskBlueprint,
    TaskInfo,
    TrackPlan,
)
from conductor_tools.parser import (
    PHASE_HEADER_RE,
    TASK_RE,
    TASK_SHA_BARE_RE,
    TASK_SHA_RE,
    is_metadata_path,
    is_test_file,
    parse_task_blueprint,
    parse_task_blueprint_markdown,
    parse_track_plan,
)
from conductor_tools.profile import PathRules, RepoProfile, load_repo_profile
from conductor_tools.strategy import (
    ParsedCommand,
    classify_task_mode,
    filter_idempotent_verification_cmd,
    infer_verification_strategy,
    is_static_analysis_cmd,
    is_type_check_cmd,
    parse_verification_commands,
    split_unquoted_and_chains,
    strip_trailing_cd_segments,
)

__all__ = [
    "GitTreeDirtyError",
    "PlanInvariantError",
    "ProcessExecutionError",
    "SupervisorInvariantError",
    "assert_post_plan_invariants",
    "audit_git_commit_and_notes",
    "check_plan_cache",
    "check_working_tree_cleanliness",
    "extract_expected_red_targets",
    "is_ephemeral_supervisor_path",
    "is_metadata_path",
    "is_red_production_violation",
    "is_static_analysis_cmd",
    "is_supervisor_log_path",
    "is_test_file",
    "is_type_check_cmd",
    "normalize_repo_path",
    "parse_test_failure_markers",
    "parse_verification_commands",
    "resolve_target_verification_commands",
    "revert_false_task_completion",
    "verify_checkpoint_commit_and_notes",
    "verify_exempt_task",
    "verify_green_task",
    "verify_red_task",
    "verify_task_execution",
]

_UNSET_TYPE_CHECK: Final[object] = object()

_DEFAULT_CODE_EXTS: Final[tuple[str, ...]] = (
    ".tsx",
    ".jsx",
    ".mjs",
    ".cjs",
    ".ts",
    ".js",
    ".py",
)
_NON_MODULE_EXTS: Final[tuple[str, ...]] = (
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".go",
    ".rs",
    ".md",
    ".markdown",
    ".toml",
    ".json",
    ".yaml",
    ".yml",
    ".sh",
    ".sql",
    ".css",
    ".html",
)
_STDLIB_MODULE_PREFIXES: Final[tuple[str, ...]] = (
    "unittest.",
    "pytest.",
    "dataclasses.",
    "pathlib.",
    "typing.",
    "collections.",
    "functools.",
    "itertools.",
    "subprocess.",
    "tempfile.",
    "os.",
    "sys.",
    "re.",
    "json.",
)

_SKIP_WALK_DIRS: Final[frozenset[str]] = frozenset(
    {
        ".git",
        "node_modules",
        ".next",
        ".venv",
        "venv",
        "__pycache__",
        "dist",
        "build",
    }
)
_REVIEW_FIXES_RE = re.compile(r"^review\s+fixes\b", re.IGNORECASE)
_BACKTICK_DOTTED_MOD_RE = re.compile(
    r"`([a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)+)`"
)
_EXEMPT_TS_CODES: Final[frozenset[str]] = frozenset({"2305", "2307", "2614", "2724"})
_EXCERPT_MAX_LINES: Final[int] = 40
_EXCERPT_MAX_CHARS: Final[int] = 2000
_ANSI_CSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

_ANY_TS_DIAGNOSTIC_RE = re.compile(
    r"\bTS(\d{4})(?:\s*\[ERROR\])?:\s*([^\r\n]*)",
    re.IGNORECASE,
)
_TS_MISSING_EXPORT_RE = re.compile(
    r"""^Module\s+['"]+(?P<mod>[^'"]+)['"]+\s+has\s+no\s+exported\s+member\b""",
    re.IGNORECASE,
)
_TS2724_MISSING_EXPORT_RE = re.compile(
    r"""^(?:Module\s+)?['"]+(?P<mod>[^'"]+)['"]+\s+has\s+no\s+exported\s+member(?:\s+named)?\b""",
    re.IGNORECASE,
)
_TS2307_MISSING_MODULE_RE = re.compile(
    r"""^Cannot\s+find\s+module\s+['"]+(?P<mod>[^'"]+)['"]+""",
    re.IGNORECASE,
)
_ANY_SYNTAX_ERROR_RE = re.compile(r"\bSyntaxError\b[^\r\n]*", re.IGNORECASE)
_ESM_MISSING_EXPORT_RE = re.compile(
    r"""^SyntaxError:\s+The\s+requested\s+module\s+['"]+(?P<mod>[^'"]+)['"]+\s+does\s+not\s+provide\s+an\s+export\s+named\s+['"][^'"]+['"]""",
    re.IGNORECASE,
)
_JEST_SUITE_CRASH_RE = re.compile(r"\bTest suite failed to run\b", re.IGNORECASE)

_HARD_SYNTAX_OR_NON_TS2307_RES: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"\bIndentationError\b", re.IGNORECASE),
    re.compile(r"\bReferenceError\b", re.IGNORECASE),
    re.compile(r"\bTS(?!(?:2305|2307|2614|2724)\b)\d{4}(?:\s*\[ERROR\])?:", re.IGNORECASE),
)
_NON_LOADER_UNITTEST_ERROR_RE = re.compile(
    r"^ERROR:\s+\S+\s+\((?!unittest\.loader\._FailedTest\b)[^)]+\)",
    re.MULTILINE,
)
_MISSING_MODULE_RES: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"ModuleNotFoundError:\s+No module named\s+['\"]([^'\"]+)['\"]"),
    re.compile(
        r"ImportError:\s+cannot import name\s+['\"][^'\"]+['\"]\s+from\s+['\"]([^'\"]+)['\"]"
    ),
    re.compile(r"""(?:TS2307(?:\s*\[ERROR\])?:\s*)?Cannot find module\s+['"]+([^'"]+)['"]+"""),
    re.compile(
        r"""TS(?:2305|2614)(?:\s*\[ERROR\])?:\s*Module\s+['"]+([^'"]+)['"]+\s+has\s+no\s+exported\s+member\b""",
        re.IGNORECASE,
    ),
    re.compile(
        r"""TS2724(?:\s*\[ERROR\])?:\s*(?:Module\s+)?['"]+([^'"]+)['"]+\s+has\s+no\s+exported\s+member(?:\s+named)?\b""",
        re.IGNORECASE,
    ),
    re.compile(
        r"""SyntaxError:\s+The\s+requested\s+module\s+['"]+([^'"]+)['"]+\s+does\s+not\s+provide\s+an\s+export\s+named\s+['"][^'"]+['"]""",
        re.IGNORECASE,
    ),
)
_SYNTAX_ERROR_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"\bSyntaxError\b", re.IGNORECASE),
    re.compile(r"\bIndentationError\b", re.IGNORECASE),
    re.compile(r"Cannot find module\b", re.IGNORECASE),
    re.compile(r"\bReferenceError\b", re.IGNORECASE),
    re.compile(r"\bImportError\b", re.IGNORECASE),
    re.compile(r"\bModuleNotFoundError\b", re.IGNORECASE),
    re.compile(r"^ERROR:\s+\S+\s+\(", re.MULTILINE),
    re.compile(r"\bTS\d{4}(?:\s*\[ERROR\])?:", re.IGNORECASE),
)
_ASSERTION_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"expect\(", re.IGNORECASE),
    re.compile(r"\bExpected:\s+", re.IGNORECASE),
    re.compile(r"\bReceived:\s+", re.IGNORECASE),
    re.compile(r"\bAssertionError\b", re.IGNORECASE),
    re.compile(r"^FAIL:\s+", re.MULTILINE),
    re.compile(r"FAILED \(failures=", re.IGNORECASE),
    re.compile(r"\bFAILED\s*\|\s*\d+\s+passed\s*\|\s*[1-9]\d*\s+failed\b", re.IGNORECASE),
    re.compile(
        r"\.\.\.\s+FAILED\s+\(<?(?:\d+m\s*)?\d+(?:\.\d+)?(?:[\u00b5\u03bcu]s|ms|s|m)\)",
        re.IGNORECASE,
    ),
    re.compile(
        r"^\s*\u25cf\s+(?!Test suite failed to run\b)\S",
        re.MULTILINE | re.IGNORECASE,
    ),
    re.compile(
        r"^Tests:\s+(?:.*\b)?[1-9]\d*\s+failed\b",
        re.MULTILINE | re.IGNORECASE,
    ),
    re.compile(
        r"\bTypeError:\s+[^\r\n]+\bis not a function\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bassert\s+", re.IGNORECASE),
)
_CHECKBOX_X_RE = re.compile(r"^(\s*-\s*)\[[xX]\]")


def _resolve_work_dir_and_profile(
    cwd: Optional[Path],
    profile: Optional[RepoProfile],
) -> tuple[Path, RepoProfile]:
    """Resolve working directory and `RepoProfile` (loading from disk when omitted)."""
    work_dir = Path(cwd) if cwd is not None else Path.cwd()
    prof = profile if profile is not None else load_repo_profile(work_dir)
    return work_dir, prof


# ---------------------------------------------------------------------------
# Plan Cache & Tier 1 Post-Plan Invariants
# ---------------------------------------------------------------------------


def check_plan_cache(
    track_dir: Path,
    phase_num: int,
    task_num: int,
    force_plan: bool = False,
    profile: Optional[RepoProfile] = None,
) -> tuple[bool, Path]:
    """Return `(is_valid_cache, plan_path)` for a Tier 1 task blueprint file."""
    plan_path = Path(track_dir) / f"phase-{phase_num}-task-{task_num}-plan.md"
    if force_plan or not plan_path.is_file():
        return (False, plan_path)
    try:
        content = plan_path.read_text(encoding="utf-8")
    except OSError:
        return (False, plan_path)
    if not content.strip():
        return (False, plan_path)
    rules = profile.paths if profile is not None else PathRules()
    blueprint = parse_task_blueprint_markdown(content, plan_path, path_rules=rules)
    return (not blueprint.is_empty, plan_path)


def assert_post_plan_invariants(
    track_dir: Path,
    phase_num: int,
    task_num: int,
    cwd: Optional[Path] = None,
    profile: Optional[RepoProfile] = None,
) -> None:
    """Validate blueprint structure, verification command syntax, and working-tree purity."""
    work_dir, prof = _resolve_work_dir_and_profile(cwd, profile)
    plan_path = Path(track_dir) / f"phase-{phase_num}-task-{task_num}-plan.md"
    if not plan_path.is_file():
        raise PlanInvariantError(f"Plan file missing: {plan_path}")
    try:
        content = plan_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PlanInvariantError(f"Unable to read plan file {plan_path}: {exc}") from exc
    if not content.strip():
        raise PlanInvariantError(f"Plan file is empty: {plan_path}")

    blueprint = parse_task_blueprint_markdown(content, plan_path, path_rules=prof.paths)
    if blueprint.is_empty:
        raise PlanInvariantError(
            f"Plan blueprint has no targets or verification commands: {plan_path}"
        )

    for cmd_line in blueprint.verification_commands:
        try:
            parse_verification_commands(cmd_line, work_dir, check_cd_exists=False)
        except ValueError as exc:
            raise PlanInvariantError(
                f"Invalid verification command in {plan_path}: {exc}"
            ) from exc

    _, dirty_files = check_working_tree_cleanliness(
        work_dir, ignore_ephemeral=False, path_rules=prof.paths
    )
    target_plan_name = f"phase-{phase_num}-task-{task_num}-plan.md"
    violations = [
        norm
        for raw_path in dirty_files
        if (norm := normalize_repo_path(raw_path)) != target_plan_name
        and not norm.endswith(f"/{target_plan_name}")
        and not is_supervisor_log_path(norm, path_rules=prof.paths)
    ]
    if violations:
        raise PlanInvariantError(
            f"Tier 1 planning modified forbidden files: {', '.join(violations)}"
        )


# ---------------------------------------------------------------------------
# Red Production Violation & Target-Scoped Failure Marker Parsing
# ---------------------------------------------------------------------------


def is_red_production_violation(
    filepath: str,
    profile: Optional[RepoProfile] = None,
) -> bool:
    """Return True if `filepath` represents production code or manifest modified during Red phase."""
    rules = profile.paths if profile is not None else PathRules()
    clean = normalize_repo_path(filepath)
    if not clean or is_metadata_path(clean, rules) or is_test_file(clean, rules):
        return False

    test_dir_set = set(rules.test_dirs)
    parts = clean.split("/")
    if any(seg in test_dir_set for seg in parts[:-1]):
        return False
    if clean in rules.manifest_files or parts[-1] in rules.manifest_files:
        return True

    prod_prefixes = tuple(p for p in rules.code_prefixes if p.rstrip("/") not in test_dir_set)
    if any(clean.startswith(p) for p in prod_prefixes):
        return True
    return bool(rules.code_extensions and clean.endswith(rules.code_extensions))


def _strip_module_uri_and_work_dir(
    raw: str,
    *,
    work_dir: Optional[Path] = None,
) -> str:
    """Strip quote wrappers, `file://` URIs (percent-decoded), and `work_dir` root prefixes."""
    cleaned = raw.strip().strip("`'\"").strip()
    if cleaned.lower().startswith("file://"):
        parsed = urlparse(cleaned)
        path_part = unquote(parsed.path)
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            path_part = f"/{parsed.netloc}{path_part}"
        if re.match(r"^/[A-Za-z]:/", path_part):
            path_part = path_part[1:]
        cleaned = path_part.strip()

    cleaned = cleaned.replace("\\", "/")

    if work_dir is not None:
        candidate_roots: list[str] = []
        raw_root = str(work_dir).replace("\\", "/").rstrip("/")
        if raw_root:
            candidate_roots.append(raw_root)
        try:
            resolved_root = str(work_dir.resolve()).replace("\\", "/").rstrip("/")
            if resolved_root and resolved_root not in candidate_roots:
                candidate_roots.append(resolved_root)
        except OSError:
            pass

        for root_str in candidate_roots:
            if cleaned == root_str:
                cleaned = ""
                break
            if cleaned.startswith(f"{root_str}/"):
                cleaned = cleaned[len(root_str) + 1 :]
                break

    return cleaned


def _normalize_module_token(
    raw: str,
    code_extensions: Sequence[str],
    *,
    work_dir: Optional[Path] = None,
) -> tuple[str, str]:
    """Normalize a module specifier or file path into `(dotted_name, leaf_stem)`."""
    cleaned = _strip_module_uri_and_work_dir(raw, work_dir=work_dir)
    changed = True
    while changed:
        changed = False
        for prefix in ("@/", "~/", "./", "../", "/"):
            if cleaned.startswith(prefix):
                cleaned = cleaned[len(prefix) :]
                changed = True

    all_exts = sorted(set(code_extensions) | set(_DEFAULT_CODE_EXTS), key=len, reverse=True)
    for ext in all_exts:
        if ext and cleaned.endswith(ext):
            cleaned = cleaned[: -len(ext)]
            break

    for trailing in ("/__init__", "/index"):
        if cleaned.endswith(trailing):
            cleaned = cleaned[: -len(trailing)]
            break

    dotted = cleaned.replace("/", ".").strip(".")
    stem = dotted.split(".")[-1] if dotted else ""
    return dotted, stem


def _is_test_module_spec(raw_mod: str, rules: PathRules) -> bool:
    """Return True when a module specifier or path points to a test module or helper."""
    norm = raw_mod.strip().strip("`'\"")
    if not norm:
        return False
    if any(norm.endswith(s) for s in rules.test_suffixes) or ".test." in norm or ".spec." in norm:
        return True

    parts = [p for p in re.split(r"[./\\]+", norm) if p and p != ".."]
    if not parts:
        return False
    if any(p in set(rules.test_dirs) for p in parts):
        return True

    last = parts[-1]
    if any(last.startswith(prefix) for prefix in rules.test_prefixes):
        return True

    stem_suffixes = {"_test", ".test", ".spec"}
    for suffix in rules.test_suffixes:
        dot_idx = suffix.rfind(".")
        stem = suffix[:dot_idx] if dot_idx > 0 else suffix
        if stem:
            stem_suffixes.add(stem)
    return any(last.endswith(s) for s in stem_suffixes)


def _is_non_test_target(norm: str, rules: PathRules) -> bool:
    """Return True if a normalized path is neither metadata nor a test file/module."""
    return (
        bool(norm)
        and not is_metadata_path(norm, rules)
        and not is_test_file(norm, rules)
        and not _is_test_module_spec(norm, rules)
    )


def extract_expected_red_targets(
    task: TaskInfo,
    *,
    blueprint: Optional[TaskBlueprint] = None,
    plan_file: Optional[Path] = None,
    profile: Optional[RepoProfile] = None,
) -> tuple[str, ...]:
    """Extract deduplicated non-test target files and dotted modules for a Red task."""
    rules = profile.paths if profile is not None else PathRules()
    targets: list[str] = []
    seen: set[str] = set()

    def _add(candidate: str) -> None:
        if candidate and candidate not in seen:
            seen.add(candidate)
            targets.append(candidate)

    if blueprint is not None:
        for raw_target in blueprint.target_files:
            norm = normalize_repo_path(raw_target)
            if _is_non_test_target(norm, rules):
                _add(norm)

    text_sources: list[str] = [task.description, *task.subtasks]
    if plan_file is not None and plan_file.is_file():
        try:
            text_sources.append(plan_file.read_text(encoding="utf-8"))
        except OSError:
            pass

    exts = rules.code_extensions or PathRules().code_extensions
    ext_alt = "|".join(
        re.escape(ext.lstrip(".")) for ext in sorted(set(exts), key=len, reverse=True) if ext
    )
    file_path_re = re.compile(rf"\b([a-zA-Z0-9_\-/\.]+\.(?:{ext_alt}))\b")
    non_mod_exts = tuple(set(_NON_MODULE_EXTS) | set(rules.code_extensions))

    for text in text_sources:
        for match in file_path_re.findall(text):
            norm = normalize_repo_path(match)
            if _is_non_test_target(norm, rules):
                _add(norm)
        for mod in _BACKTICK_DOTTED_MOD_RE.findall(text):
            if (
                mod.lower().endswith(non_mod_exts)
                or mod.startswith(_STDLIB_MODULE_PREFIXES)
                or _is_test_module_spec(mod, rules)
            ):
                continue
            _add(mod)

    return tuple(targets)


def _is_expected_red_target_module(
    missing_mod: str,
    expected_targets: Sequence[str],
    *,
    work_dir: Optional[Path],
    path_rules: PathRules,
) -> bool:
    """Return True if `missing_mod` matches an expected Red target or non-test package root."""
    rel_mod = _strip_module_uri_and_work_dir(missing_mod, work_dir=work_dir)
    if not rel_mod or _is_test_module_spec(rel_mod, path_rules):
        return False

    mod_dotted, mod_stem = _normalize_module_token(
        rel_mod, path_rules.code_extensions, work_dir=work_dir
    )
    if not mod_dotted:
        return False

    non_test_targets: list[str] = []
    for raw_target in expected_targets:
        rel_target = _strip_module_uri_and_work_dir(raw_target, work_dir=work_dir)
        if (
            rel_target
            and not is_test_file(rel_target, path_rules)
            and not _is_test_module_spec(rel_target, path_rules)
        ):
            non_test_targets.append(rel_target)

    for target in non_test_targets:
        target_leaf_stem = Path(target.replace("\\", "/")).stem
        t_dotted, _ = _normalize_module_token(
            target, path_rules.code_extensions, work_dir=work_dir
        )
        if t_dotted and (
            mod_dotted == t_dotted
            or mod_dotted.endswith(f".{t_dotted}")
            or t_dotted.endswith(f".{mod_dotted}")
            or ("." not in t_dotted and mod_stem == t_dotted)
            or (
                rel_mod.startswith("./")
                and mod_dotted in ("index", "__init__")
                and target_leaf_stem == mod_dotted
            )
        ):
            return True

    if not non_test_targets and work_dir is not None and "." in mod_dotted:
        root_pkg = mod_dotted.split(".")[0]
        test_dir_set = set(path_rules.test_dirs)
        non_test_prefixes = {
            p for p in path_rules.code_prefixes if p.rstrip("/") not in test_dir_set
        }
        for current_root, dirnames, _ in os.walk(work_dir):
            root_path = Path(current_root)
            pruned: list[str] = []
            for dirname in dirnames:
                if dirname in _SKIP_WALK_DIRS or dirname in test_dir_set:
                    continue
                candidate = root_path / dirname
                rel_str = normalize_repo_path(str(candidate.relative_to(work_dir)))
                if is_metadata_path(rel_str, path_rules):
                    continue
                if dirname == root_pkg and (
                    (candidate / "__init__.py").is_file() or f"{rel_str}/" in non_test_prefixes
                ):
                    return True
                pruned.append(dirname)
            dirnames[:] = pruned

    return False


def parse_test_failure_markers(
    output: str,
    runner_hint: Optional[str] = None,
    expected_targets: Optional[Sequence[str]] = None,
    work_dir: Optional[Path] = None,
    profile: Optional[RepoProfile] = None,
) -> tuple[bool, str]:
    """Validate that Red-phase test output contains genuine assertion or target-scoped import failures."""
    _ = runner_hint
    rules = profile.paths if profile is not None else PathRules()
    output = _ANSI_CSI_RE.sub("", output)

    if expected_targets is not None:
        for pat in _HARD_SYNTAX_OR_NON_TS2307_RES:
            if pat.search(output):
                return (False, f"Syntax or non-TS2307 type error detected ({pat.pattern})")

        for match in _ANY_TS_DIAGNOSTIC_RE.finditer(output):
            code = match.group(1)
            body = match.group(2).strip()
            if code not in _EXEMPT_TS_CODES:
                return (False, f"Non-exempt TypeScript diagnostic detected (TS{code})")
            if code in ("2305", "2614"):
                body_match = _TS_MISSING_EXPORT_RE.match(body)
            elif code == "2724":
                body_match = _TS2724_MISSING_EXPORT_RE.match(body)
            else:
                body_match = _TS2307_MISSING_MODULE_RE.match(body)
            if body_match is None:
                return (False, f"Unparseable TS{code} diagnostic detected")
            mod = body_match.group("mod")
            if not _is_expected_red_target_module(
                mod, expected_targets, work_dir=work_dir, path_rules=rules
            ):
                return (False, f"Non-target TS{code} diagnostic detected: {mod}")

        for match in _ANY_SYNTAX_ERROR_RE.finditer(output):
            esm_match = _ESM_MISSING_EXPORT_RE.match(match.group(0))
            if esm_match is None:
                return (False, "Non-ESM SyntaxError detected")
            mod = esm_match.group("mod")
            if not _is_expected_red_target_module(
                mod, expected_targets, work_dir=work_dir, path_rules=rules
            ):
                return (False, f"Non-target ESM missing-export SyntaxError detected: {mod}")

        if not _NON_LOADER_UNITTEST_ERROR_RE.search(output):
            missing_mods = list(
                dict.fromkeys(mod for pat in _MISSING_MODULE_RES for mod in pat.findall(output))
            )
            if missing_mods and all(
                _is_expected_red_target_module(
                    mod, expected_targets, work_dir=work_dir, path_rules=rules
                )
                for mod in missing_mods
            ):
                return (
                    True,
                    f"Target-scoped missing-module Red failure detected: {', '.join(missing_mods)}",
                )

    for pat in _SYNTAX_ERROR_PATTERNS:
        if pat.search(output):
            return (False, f"Syntax/import/load error detected ({pat.pattern})")

    if _JEST_SUITE_CRASH_RE.search(output):
        return (False, "Jest test suite crashed before executing tests")

    for pat in _ASSERTION_PATTERNS:
        if pat.search(output):
            return (True, f"Assertion failure marker matched ({pat.pattern})")

    return (False, "No assertion failure markers detected in test output")


# ---------------------------------------------------------------------------
# Shared Verification Command Execution & Active Gates (Red, Green, Exempt)
# ---------------------------------------------------------------------------


def _parse_command_groups(
    cmd: Union[str, Sequence[str]],
    work_dir: Path,
    label: str,
    *,
    cmd_lines: Optional[Sequence[str]] = None,
) -> list[list[ParsedCommand]]:
    """Parse one or more independent verification commands via `parse_verification_commands`."""
    raw_items: Sequence[Union[str, Sequence[str]]] = (
        cmd_lines if cmd_lines is not None else (cmd,)
    )
    groups: list[list[ParsedCommand]] = []
    for item in raw_items:
        try:
            groups.append(parse_verification_commands(item, work_dir, check_cd_exists=True))
        except ValueError as exc:
            raise SupervisorInvariantError(f"Invalid {label} {item!r}: {exc}") from exc
    return groups


def _run_verification_segment(seg: ParsedCommand) -> subprocess.CompletedProcess[str]:
    """Execute a single `ParsedCommand` with `shell=False` and merged env overrides."""
    run_kwargs: dict[str, object] = {
        "capture_output": True,
        "text": True,
        "cwd": str(seg.cwd),
    }
    if seg.env_overrides:
        run_kwargs["env"] = {**os.environ, **seg.env_overrides}
    try:
        return subprocess.run(list(seg.argv), **run_kwargs)
    except OSError as exc:
        raise SupervisorInvariantError(
            f"Failed to execute verification command '{' '.join(seg.argv)}': {exc}"
        ) from exc


def _format_bounded_output_excerpt(
    stdout: Optional[str],
    stderr: Optional[str],
    *,
    max_lines: int = _EXCERPT_MAX_LINES,
    max_chars: int = _EXCERPT_MAX_CHARS,
) -> str:
    """Return a tail-bounded combined `stdout`+`stderr` excerpt preserving both streams."""
    if max_lines <= 0 or max_chars <= 0:
        return ""
    parts = [stream.rstrip("\r\n") for stream in (stdout, stderr) if stream and stream.strip()]
    if not parts:
        return ""
    lines = "\n".join(parts).splitlines()
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
    excerpt = "\n".join(lines)
    if len(excerpt) > max_chars:
        excerpt = excerpt[-max_chars:]
    return excerpt


def _run_checked_command(
    cmd: Union[str, Sequence[str]],
    work_dir: Path,
    label: str,
    *,
    cmd_lines: Optional[Sequence[str]] = None,
) -> None:
    """Parse and run all segments of `cmd`, raising `SupervisorInvariantError` on non-zero exit."""
    groups = _parse_command_groups(cmd, work_dir, label, cmd_lines=cmd_lines)
    if not groups:
        raise SupervisorInvariantError(f"{label} has no commands to execute")
    for group in groups:
        for seg in group:
            res = _run_verification_segment(seg)
            if res.returncode != 0:
                detail = _format_bounded_output_excerpt(res.stdout, res.stderr)
                suffix = f"\n{detail}" if detail else ""
                raise SupervisorInvariantError(
                    f"{label} failed (exit {res.returncode}): {' '.join(seg.argv)}{suffix}"
                )


def verify_red_task(
    test_cmd: Union[str, Sequence[str]],
    base_sha: str,
    head_sha: str = "HEAD",
    cwd: Optional[Path] = None,
    expected_targets: Optional[Sequence[str]] = None,
    test_cmds: Optional[Sequence[str]] = None,
    profile: Optional[RepoProfile] = None,
) -> bool:
    """Verify a TDD Red task fails for expected reasons without modifying production code."""
    work_dir, prof = _resolve_work_dir_and_profile(cwd, profile)
    groups = _parse_command_groups(
        test_cmd, work_dir, "Red task verification command", cmd_lines=test_cmds
    )
    if not groups:
        raise SupervisorInvariantError("Red task has no verification commands to execute")

    violations: list[str] = []
    nonzero_count = 0
    for group in groups:
        for seg in group:
            res = _run_verification_segment(seg)
            if res.returncode != 0:
                nonzero_count += 1
                valid, reason = parse_test_failure_markers(
                    f"{res.stdout or ''}\n{res.stderr or ''}",
                    expected_targets=expected_targets,
                    work_dir=work_dir,
                    profile=prof,
                )
                if not valid:
                    cmd_str = " ".join(seg.argv)
                    excerpt = _format_bounded_output_excerpt(res.stdout, res.stderr)
                    suffix = f"\n{excerpt}" if excerpt else ""
                    violations.append(
                        f"Red task failed without valid assertion/target failure markers: {reason}\n"
                        f"Command: {cmd_str}{suffix}"
                    )
                break

    if nonzero_count == 0:
        violations.append(f"Red task test unexpectedly passed (exit code 0): {test_cmd}")

    diff_paths = list(
        dict.fromkeys(
            normalize_repo_path(raw_path)
            for raw_path in get_diff_name_only(base_sha, head_sha, cwd=work_dir)
        )
    )
    for norm in diff_paths:
        if is_red_production_violation(norm, profile=prof):
            violations.append(f"Red task modified production code: {norm}")
        elif norm.endswith(".py"):
            py_path = work_dir / norm
            if py_path.is_file():
                try:
                    ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
                except (SyntaxError, UnicodeDecodeError, OSError) as exc:
                    violations.append(
                        f"Red task modified Python test with syntax error ({norm}): {exc}"
                    )

    if len(violations) == 1:
        raise SupervisorInvariantError(violations[0])
    if len(violations) > 1:
        bullet_list = "\n".join(f"- {v}" for v in violations)
        raise SupervisorInvariantError(
            f"Red task verification failed with {len(violations)} violations:\n{bullet_list}"
        )

    return True


def verify_green_task(
    test_cmd: Union[str, Sequence[str]],
    cwd: Optional[Path] = None,
    type_check_cmd: object = _UNSET_TYPE_CHECK,
    profile: Optional[RepoProfile] = None,
    test_cmds: Optional[Sequence[str]] = None,
) -> bool:
    """Verify a TDD Green task passes its test command(s) and optional type-check gate."""
    work_dir, prof = _resolve_work_dir_and_profile(cwd, profile)
    _run_checked_command(
        test_cmd, work_dir, "Green task verification command", cmd_lines=test_cmds
    )

    effective_tc = (
        prof.type_check.cmd if type_check_cmd is _UNSET_TYPE_CHECK else type_check_cmd
    )
    if effective_tc:
        _run_checked_command(
            effective_tc,  # type: ignore[arg-type]
            work_dir,
            "Green task type-check command",
        )

    return True


def verify_exempt_task(
    exempt_category: str,
    base_sha: Optional[str] = None,
    head_sha: str = "HEAD",
    cwd: Optional[Path] = None,
    profile: Optional[RepoProfile] = None,
) -> bool:
    """Verify an `[exempt: <category>]` task using declarative `RepoProfile.exempt` rules."""
    work_dir, prof = _resolve_work_dir_and_profile(cwd, profile)
    cat = exempt_category.strip().lower()
    if cat not in prof.exempt:
        raise SupervisorInvariantError(f"Unknown exempt category: {exempt_category}")
    rule = prof.exempt[cat]

    if rule.diff_extensions or rule.require_non_empty_diff:
        diff_files = [
            normalize_repo_path(f)
            for f in get_diff_name_only(base_sha or "HEAD~1", head_sha, cwd=work_dir)
            if f.strip()
        ]
        if rule.require_non_empty_diff and not diff_files:
            raise SupervisorInvariantError(f"Exempt '{cat}' task produced an empty diff")
        if rule.diff_extensions:
            for norm in diff_files:
                if not norm.endswith(rule.diff_extensions):
                    raise SupervisorInvariantError(
                        f"Exempt '{cat}' task modified disallowed file: {norm}"
                    )
                file_path = work_dir / norm
                if not file_path.is_file():
                    raise SupervisorInvariantError(
                        f"Exempt '{cat}' diff file is missing on disk: {norm}"
                    )
                try:
                    if not file_path.read_text(encoding="utf-8").strip():
                        raise SupervisorInvariantError(
                            f"Exempt '{cat}' diff file is empty: {norm}"
                        )
                except OSError as exc:
                    raise SupervisorInvariantError(
                        f"Unable to read exempt '{cat}' file {norm}: {exc}"
                    ) from exc

        extra_cmds = [c for c in rule.commands if not c.strip().lower().startswith("git diff")]
    else:
        extra_cmds = list(rule.commands)

    for cmd in extra_cmds:
        _run_checked_command(cmd, work_dir, f"exempt '{cat}' command")

    return True


# ---------------------------------------------------------------------------
# In-Process Command Resolution, High-Level Task Router & Plan Rollback
# ---------------------------------------------------------------------------


def resolve_target_verification_commands(
    track_plan: TrackPlan,
    phase_num: int,
    task: TaskInfo,
    *,
    profile: Optional[RepoProfile] = None,
    cwd: Optional[Path] = None,
    blueprint: Optional[TaskBlueprint] = None,
) -> tuple[list[str], bool]:
    """Resolve filtered verification commands and Python-only flag via in-process strategy."""
    work_dir, prof = _resolve_work_dir_and_profile(cwd, profile)
    try:
        mode = classify_task_mode(
            task.description,
            exempt=task.exempt,
            is_checkpoint=task.is_checkpoint,
            profile=prof,
        )
        strat = infer_verification_strategy(
            track_plan,
            phase_num,
            task.task_num,
            task=task,
            blueprint=blueprint,
            profile=prof,
            cwd=work_dir,
        )
    except ConductorError as exc:
        raise SupervisorInvariantError(str(exc)) from exc

    test_cmds: list[str] = []
    seen_cmds: set[str] = set()
    for raw_cmd in strat.commands:
        filtered = filter_idempotent_verification_cmd(raw_cmd, prof.safety)
        if not filtered:
            continue
        segments = split_unquoted_and_chains(filtered, reject_shell_ops=False)
        kept = (
            [seg for seg in segments if not is_static_analysis_cmd(seg, prof.supervisor)]
            if mode == PromptMode.RED
            else [seg for seg in segments if not is_type_check_cmd(seg, prof.type_check)]
        )
        kept = strip_trailing_cd_segments(kept)
        if kept and (joined := " && ".join(kept)) not in seen_cmds:
            seen_cmds.add(joined)
            test_cmds.append(joined)

    py_tokens = ("python", "pytest", "unittest")
    non_py_tokens = (".ts", ".tsx", ".js", ".jsx", "jest", "playwright", "deno")
    is_py_only = strat.is_python_only or (
        bool(test_cmds)
        and all(
            any(tok in cmd.lower() for tok in py_tokens)
            and not any(tok in cmd.lower() for tok in non_py_tokens)
            for cmd in test_cmds
        )
    )

    if not test_cmds and prof.supervisor.default_test_cmd:
        test_cmds = [prof.supervisor.default_test_cmd]

    return (test_cmds, is_py_only)


def verify_task_execution(
    track_name: str,
    phase_num: int,
    task_num: int,
    base_sha: Optional[str] = None,
    cwd: Optional[Path] = None,
    profile: Optional[RepoProfile] = None,
) -> bool:
    """High-level post-turn verification router for Exempt, Red, and Green tasks."""
    work_dir, prof = _resolve_work_dir_and_profile(cwd, profile)
    track_dir = resolve_track_dir(track_name, work_dir, prof.planning) or (
        work_dir / prof.planning.tracks_dir / track_name
    ).resolve()
    track_plan = parse_track_plan(track_dir, track_name=track_name)

    phase = track_plan.phases.get(phase_num)
    if phase is None:
        raise SupervisorInvariantError(f"Phase {phase_num} not found in {track_plan.plan_path}")
    task = next((t for t in phase.tasks if t.task_num == task_num), None)
    if task is None:
        raise SupervisorInvariantError(
            f"Phase {phase_num} Task {task_num} not found in {track_plan.plan_path}"
        )

    try:
        mode = classify_task_mode(
            task.description,
            exempt=task.exempt,
            is_checkpoint=task.is_checkpoint,
            profile=prof,
        )
    except ConductorError as exc:
        raise SupervisorInvariantError(str(exc)) from exc

    if mode == PromptMode.CHECKPOINT:
        raise SupervisorInvariantError(
            f"Phase {phase_num} Task {task_num} is a checkpoint task; "
            "verify via verify_checkpoint_commit_and_notes"
        )

    if mode == PromptMode.EXEMPT or task.exempt:
        return verify_exempt_task(
            task.exempt or "", base_sha=base_sha, cwd=work_dir, profile=prof
        )

    plan_file = track_dir / f"phase-{phase_num}-task-{task.task_num}-plan.md"
    has_plan = plan_file.is_file()
    blueprint = (
        parse_task_blueprint(
            plan_file,
            path_rules=prof.paths,
            task_desc=task.description,
            subtasks=task.subtasks,
        )
        if has_plan
        else None
    )

    test_cmds, is_py_only = resolve_target_verification_commands(
        track_plan, phase_num, task, profile=prof, cwd=work_dir, blueprint=blueprint
    )

    if mode == PromptMode.RED:
        expected_targets = extract_expected_red_targets(
            task,
            blueprint=blueprint,
            plan_file=(plan_file if has_plan else None),
            profile=prof,
        )
        return verify_red_task(
            test_cmd=" && ".join(test_cmds),
            base_sha=base_sha or "HEAD~1",
            cwd=work_dir,
            expected_targets=expected_targets,
            test_cmds=(test_cmds if len(test_cmds) > 1 else None),
            profile=prof,
        )

    all_files = (
        tuple(dict.fromkeys((*blueprint.target_files, *blueprint.referenced_test_files)))
        if blueprint is not None
        else ()
    )
    should_run_type_check = bool(prof.type_check.cmd) and (
        not prof.type_check.extensions
        or (
            any(f.endswith(prof.type_check.extensions) for f in all_files)
            if all_files
            else (not is_py_only or ".py" in prof.type_check.extensions)
        )
    )
    type_check_cmd = prof.type_check.cmd if should_run_type_check else None

    return verify_green_task(
        test_cmd=(test_cmds[0] if len(test_cmds) == 1 else " && ".join(test_cmds)),
        cwd=work_dir,
        type_check_cmd=type_check_cmd,
        profile=prof,
        test_cmds=(test_cmds if len(test_cmds) > 1 else None),
    )


def revert_false_task_completion(
    track_dir: Path,
    phase_num: int,
    task_num: int,
    cwd: Optional[Path] = None,
) -> bool:
    """Revert an unverified `[x]` task completion in `plan.md` back to `[ ]` and commit."""
    work_dir = Path(cwd) if cwd is not None else Path.cwd()
    plan_path = Path(track_dir) / "plan.md"
    if not plan_path.is_file():
        return False

    try:
        track_plan = parse_track_plan(Path(track_dir))
    except (ConductorError, OSError):
        return False

    phase = track_plan.phases.get(phase_num)
    task = (
        next((t for t in phase.tasks if t.task_num == task_num), None)
        if phase is not None
        else None
    )
    if task is None or task.status != "complete":
        return False

    lines = plan_path.read_text(encoding="utf-8").splitlines(keepends=True)
    replaced = False
    seen_phases: list[int] = []
    current_phase_num: Optional[int] = None
    in_review_fixes = False
    current_task_num = 0

    for idx, line in enumerate(lines):
        if line.endswith("\r\n"):
            body, eol = line[:-2], "\r\n"
        elif line.endswith("\n"):
            body, eol = line[:-1], "\n"
        else:
            body, eol = line, ""

        phase_match = PHASE_HEADER_RE.match(body)
        if phase_match:
            raw_num = phase_match.group(2)
            raw_title = phase_match.group(3).strip()
            if raw_num is None and _REVIEW_FIXES_RE.match(raw_title) and current_phase_num is not None:
                in_review_fixes = True
                continue
            in_review_fixes = False
            current_phase_num = (
                int(raw_num) if raw_num else ((max(seen_phases) + 1) if seen_phases else 1)
            )
            seen_phases.append(current_phase_num)
            current_task_num = 0
            continue

        if current_phase_num is None or in_review_fixes:
            continue

        if TASK_RE.match(body):
            current_task_num += 1
            if (
                current_phase_num == phase_num
                and current_task_num == task_num
                and body.strip() == task.raw_line
            ):
                new_body = _CHECKBOX_X_RE.sub(r"\1[ ]", body, count=1)
                if task.commit_sha:
                    stripped_any_tag = False
                    while True:
                        stripped_tag = TASK_SHA_RE.sub("", new_body)
                        if stripped_tag == new_body:
                            break
                        new_body = stripped_tag
                        stripped_any_tag = True
                    if not stripped_any_tag:
                        new_body = TASK_SHA_BARE_RE.sub("", new_body)
                lines[idx] = f"{new_body}{eol}"
                replaced = True
                break

    if not replaced:
        return False

    plan_path.write_text("".join(lines), encoding="utf-8")
    try:
        git_add_and_commit(
            [plan_path],
            f"conductor(plan): revert unverified completion of Phase {phase_num} Task {task_num}",
            cwd=work_dir,
        )
    except (ProcessExecutionError, ConductorError, OSError) as exc:
        print(
            f"Warning: reverted {plan_path} on disk but failed to commit rollback: {exc}",
            file=sys.stderr,
        )
    return True
