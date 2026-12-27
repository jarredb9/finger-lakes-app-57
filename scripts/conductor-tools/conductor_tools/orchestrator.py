"""Turn orchestrator and skip-gate predicates backed by in-process `conductor_tools` seams."""

from __future__ import annotations

from pathlib import Path
import sys
import time
from typing import Optional

from conductor_tools.git_scope import (
    resolve_repo_root,
    resolve_track_dir,
    verify_git_commit,
)
from conductor_tools.models import (
    ConductorError,
    GitTreeDirtyError,
    PhaseInfo,
    PlanInvariantError,
    ProcessExecutionError,
    PromptMode,
    ReviewResult,
    SupervisorInvariantError,
    TaskInfo,
    TurnStreamConfig,
)
from conductor_tools.parser import (
    parse_review_severity,
    parse_track_plan,
)
from conductor_tools.process import (
    DEFAULT_CHECKPOINT_MODEL,
    DEFAULT_EXEC_MODEL,
    DEFAULT_PLAN_MODEL,
    DEFAULT_REPAIR_MODEL,
    DEFAULT_REVIEW_MODEL,
    run_agy_turn,
)
from conductor_tools.profile import (
    RepoProfile,
    load_repo_profile,
)
from conductor_tools.streaming import (
    capture_conversation_id,
    extract_conversation_id_from_log,
    snapshot_brain_dirs,
)
from conductor_tools.supervisor import (
    assert_post_plan_invariants,
    audit_git_commit_and_notes,
    check_plan_cache,
    check_working_tree_cleanliness,
    revert_false_task_completion,
    verify_checkpoint_commit_and_notes,
    verify_task_execution,
)
from conductor_tools.templates import (
    build_review_prompt,
    generate_turn_prompt,
)

__all__ = [
    "ConductorError",
    "DEFAULT_CHECKPOINT_MODEL",
    "DEFAULT_EXEC_MODEL",
    "DEFAULT_PLAN_MODEL",
    "DEFAULT_REPAIR_MODEL",
    "DEFAULT_REVIEW_MODEL",
    "GitTreeDirtyError",
    "PhaseInfo",
    "PlanInvariantError",
    "ProcessExecutionError",
    "PromptMode",
    "RepoProfile",
    "ReviewResult",
    "SupervisorInvariantError",
    "TaskInfo",
    "TurnStreamConfig",
    "assert_post_plan_invariants",
    "audit_git_commit_and_notes",
    "build_review_prompt",
    "capture_conversation_id",
    "check_plan_cache",
    "check_working_tree_cleanliness",
    "dispatch_gate1_checkpoint",
    "dispatch_gate2_review",
    "dispatch_recovery_turn",
    "dispatch_tier1_planning",
    "dispatch_tier2_execution",
    "dispatch_verification_repair_turn",
    "extract_conversation_id_from_log",
    "format_gate2_skip_reason",
    "generate_turn_prompt",
    "is_docs_only_phase",
    "load_repo_profile",
    "parse_review_severity",
    "parse_track_plan",
    "resolve_repo_root",
    "resolve_track_dir",
    "revert_false_task_completion",
    "run_agy_turn",
    "should_skip_gate2_review",
    "should_skip_tier1_plan",
    "snapshot_brain_dirs",
    "verify_checkpoint_commit_and_notes",
    "verify_git_commit",
    "verify_task_execution",
]


# ---------------------------------------------------------------------------
# Internal Helpers
# ---------------------------------------------------------------------------


def _is_docs_exempt(task: TaskInfo) -> bool:
    """Return True when `task` carries a case-insensitive `[exempt: docs]` tag."""
    return bool(task.exempt and task.exempt.strip().lower() == "docs")


def _resolve_context(
    track_name: str,
    cwd: Optional[Path] = None,
    profile: Optional[RepoProfile] = None,
) -> tuple[Path, RepoProfile, Path]:
    """Resolve `(work_dir, profile, track_dir)` without hardcoded repository assumptions."""
    work_dir = Path(cwd) if cwd is not None else resolve_repo_root()
    prof = profile if profile is not None else load_repo_profile(work_dir)
    track_dir = resolve_track_dir(track_name, work_dir, planning=prof.planning)
    if track_dir is None:
        track_dir = (work_dir / prof.planning.tracks_dir / track_name).resolve()
    return work_dir, prof, track_dir


def _run_tier2_verification_and_audit(
    track_name: str,
    track_dir: Path,
    phase_num: int,
    task_num: int,
    base_sha: str,
    work_dir: Path,
    profile: RepoProfile,
) -> None:
    """Run post-turn task verification, plan completion check, and git/notes audit."""
    verify_task_execution(
        track_name=track_name,
        phase_num=phase_num,
        task_num=task_num,
        base_sha=base_sha,
        cwd=work_dir,
        profile=profile,
    )

    track_plan = parse_track_plan(track_dir, track_name=track_name)
    phase = track_plan.phases.get(phase_num)
    task = (
        next((t for t in phase.tasks if t.task_num == task_num), None)
        if phase is not None
        else None
    )
    if task is None or task.status != "complete" or not task.commit_sha:
        raise SupervisorInvariantError(
            f"Task {task_num} in {track_dir / 'plan.md'} was not marked [x] with [commit: <sha>]."
        )

    audit_git_commit_and_notes(
        task=task,
        commit_sha=task.commit_sha,
        plan_path=track_dir / "plan.md",
        cwd=work_dir,
        base_sha=base_sha,
        supervisor=profile.supervisor,
    )


# ---------------------------------------------------------------------------
# Skip-Gate & Docs-Only Phase Predicates
# ---------------------------------------------------------------------------


def should_skip_tier1_plan(
    task: TaskInfo,
    force_plan: bool = False,
    skip_plan: bool = False,
) -> bool:
    """Return True if Tier 1 planning should be skipped for `task`."""
    if force_plan:
        return False
    if skip_plan:
        return True
    return _is_docs_exempt(task)


def is_docs_only_phase(phase: PhaseInfo) -> bool:
    """Return True if `phase` has active non-checkpoint tasks and all are `[exempt: docs]`."""
    active = [t for t in phase.tasks if not t.is_checkpoint and t.status != "skipped"]
    return bool(active) and all(_is_docs_exempt(t) for t in active)


def should_skip_gate2_review(
    phase: PhaseInfo,
    no_review: bool = False,
    force_review: bool = False,
) -> bool:
    """Return True if Gate 2 review should be skipped for `phase`."""
    if no_review:
        return True
    if force_review:
        return False
    return is_docs_only_phase(phase)


def format_gate2_skip_reason(phase_num: int, no_review: bool) -> str:
    """Format the human-readable Gate 2 review skip explanation."""
    if no_review:
        return f"Phase {phase_num} (--no-review)"
    return f"Phase {phase_num} (documentation-only phase; pass --force-review to override)"


# ---------------------------------------------------------------------------
# Turn Dispatchers
# ---------------------------------------------------------------------------


def dispatch_tier1_planning(
    track_name: str,
    phase_num: int,
    task_num: int,
    plan_model: str = DEFAULT_PLAN_MODEL,
    force_plan: bool = False,
    timeout: float = 900.0,
    cwd: Optional[Path] = None,
    stream_config: Optional[TurnStreamConfig] = None,
    profile: Optional[RepoProfile] = None,
) -> bool:
    """Dispatch a Tier 1 planning turn unless a valid cached blueprint already exists."""
    work_dir, prof, track_dir = _resolve_context(track_name, cwd=cwd, profile=profile)
    cached, _plan_path = check_plan_cache(
        track_dir, phase_num, task_num, force_plan=force_plan, profile=prof
    )
    if cached:
        return True

    prompt = generate_turn_prompt(
        track_name,
        phase_num,
        task_num,
        mode=PromptMode.PLAN,
        cwd=work_dir,
        profile=prof,
    )
    log_file = track_dir / "logs" / f"phase-{phase_num}-task-{task_num}-plan.log"
    ret, _stdout, stderr = run_agy_turn(
        prompt,
        mode="plan",
        model=plan_model,
        timeout=timeout,
        cwd=work_dir,
        log_file=log_file,
        stream_config=stream_config,
    )
    if ret != 0:
        raise ProcessExecutionError(
            f"Tier 1 planning turn failed with exit code {ret}: {stderr.strip()}"
        )

    assert_post_plan_invariants(track_dir, phase_num, task_num, cwd=work_dir, profile=prof)
    return True


def dispatch_recovery_turn(
    track_name: str,
    phase_num: int,
    task_num: int,
    exec_model: str = DEFAULT_EXEC_MODEL,
    timeout: float = 900.0,
    cwd: Optional[Path] = None,
    stream_config: Optional[TurnStreamConfig] = None,
    profile: Optional[RepoProfile] = None,
) -> bool:
    """Dispatch a recovery turn to finalize uncommitted changes from a Tier 2 turn."""
    work_dir, prof, track_dir = _resolve_context(track_name, cwd=cwd, profile=profile)
    log_file = track_dir / "logs" / f"phase-{phase_num}-task-{task_num}-recovery.log"
    prompt = generate_turn_prompt(
        track_name,
        phase_num,
        task_num,
        mode=PromptMode.RECOVERY,
        cwd=work_dir,
        profile=prof,
    )
    ret, _stdout, stderr = run_agy_turn(
        prompt,
        mode="auto",
        model=exec_model,
        timeout=timeout,
        cwd=work_dir,
        log_file=log_file,
        stream_config=stream_config,
    )
    if ret != 0:
        raise ProcessExecutionError(
            f"Recovery turn failed with exit code {ret}: {stderr.strip()}"
        )
    return True


def dispatch_verification_repair_turn(
    track_name: str,
    phase_num: int,
    task_num: int,
    error_message: str,
    exec_model: str = DEFAULT_REPAIR_MODEL,
    timeout: float = 900.0,
    cwd: Optional[Path] = None,
    stream_config: Optional[TurnStreamConfig] = None,
    profile: Optional[RepoProfile] = None,
) -> bool:
    """Dispatch a single bounded repair turn with supervisor failure context."""
    work_dir, prof, track_dir = _resolve_context(track_name, cwd=cwd, profile=profile)
    log_file = track_dir / "logs" / f"phase-{phase_num}-task-{task_num}-repair.log"
    prompt = generate_turn_prompt(
        track_name,
        phase_num,
        task_num,
        mode=PromptMode.RECOVERY,
        failure_context=error_message,
        cwd=work_dir,
        profile=prof,
    )
    ret, _stdout, stderr = run_agy_turn(
        prompt,
        mode="auto",
        model=exec_model,
        timeout=timeout,
        cwd=work_dir,
        log_file=log_file,
        stream_config=stream_config,
    )
    if ret != 0:
        raise ProcessExecutionError(
            f"Verification repair turn failed with exit code {ret}: {stderr.strip()}"
        )
    return True


def dispatch_tier2_execution(
    track_name: str,
    phase_num: int,
    task_num: int,
    exec_model: str = DEFAULT_EXEC_MODEL,
    auto_recover: bool = False,
    timeout: float = 900.0,
    cwd: Optional[Path] = None,
    skip_plan: bool = False,
    stream_config: Optional[TurnStreamConfig] = None,
    profile: Optional[RepoProfile] = None,
    repair_model: Optional[str] = None,
) -> bool:
    """Dispatch a Tier 2 execution turn with cleanliness gate, bounded repair, and rollback."""
    work_dir, prof, track_dir = _resolve_context(track_name, cwd=cwd, profile=profile)
    log_file = track_dir / "logs" / f"phase-{phase_num}-task-{task_num}-exec.log"
    base_sha = verify_git_commit("HEAD", work_dir) or "HEAD~1"

    prompt = generate_turn_prompt(
        track_name,
        phase_num,
        task_num,
        mode="exec",
        skip_plan=skip_plan,
        cwd=work_dir,
        profile=prof,
    )
    ret, _stdout, stderr = run_agy_turn(
        prompt,
        mode="auto",
        model=exec_model,
        timeout=timeout,
        cwd=work_dir,
        log_file=log_file,
        stream_config=stream_config,
    )
    if ret != 0:
        raise ProcessExecutionError(
            f"Tier 2 execution turn failed with exit code {ret}: {stderr.strip()}"
        )

    is_clean, dirty_files = check_working_tree_cleanliness(work_dir, path_rules=prof.paths)
    if not is_clean:
        if not auto_recover:
            raise GitTreeDirtyError(
                f"Working tree contains uncommitted changes ({', '.join(dirty_files)}) "
                "and --auto-recover is disabled."
            )
        dispatch_recovery_turn(
            track_name,
            phase_num,
            task_num,
            exec_model=exec_model,
            timeout=timeout,
            cwd=work_dir,
            stream_config=stream_config,
            profile=prof,
        )
        is_clean, dirty_files = check_working_tree_cleanliness(work_dir, path_rules=prof.paths)
        if not is_clean:
            raise GitTreeDirtyError(
                f"Working tree remains dirty after recovery turn: {', '.join(dirty_files)}"
            )

    try:
        _run_tier2_verification_and_audit(
            track_name=track_name,
            track_dir=track_dir,
            phase_num=phase_num,
            task_num=task_num,
            base_sha=base_sha,
            work_dir=work_dir,
            profile=prof,
        )
    except SupervisorInvariantError as first_err:
        if not auto_recover:
            revert_false_task_completion(track_dir, phase_num, task_num, cwd=work_dir)
            raise

        repair_notice = (
            f"Verification/audit failed for Phase {phase_num} Task {task_num} ({first_err}); "
            "dispatching 1 bounded verification repair turn."
        )
        if stream_config is not None and stream_config.logger is not None:
            stream_config.logger.log_error(repair_notice)
        else:
            print(f"[conductor-auto] {repair_notice}", file=sys.stderr)
        dispatch_verification_repair_turn(
            track_name,
            phase_num,
            task_num,
            error_message=str(first_err),
            exec_model=repair_model or exec_model,
            timeout=timeout,
            cwd=work_dir,
            stream_config=stream_config,
            profile=prof,
        )

        try:
            is_clean, dirty_files = check_working_tree_cleanliness(
                work_dir, path_rules=prof.paths
            )
            if not is_clean:
                raise GitTreeDirtyError(
                    "Working tree remains dirty after verification repair turn: "
                    f"{', '.join(dirty_files)}"
                )
            _run_tier2_verification_and_audit(
                track_name=track_name,
                track_dir=track_dir,
                phase_num=phase_num,
                task_num=task_num,
                base_sha=base_sha,
                work_dir=work_dir,
                profile=prof,
            )
        except SupervisorInvariantError:
            revert_false_task_completion(track_dir, phase_num, task_num, cwd=work_dir)
            raise

    return True


def dispatch_gate1_checkpoint(
    track_name: str,
    phase_num: int,
    checkpoint_model: Optional[str] = None,
    timeout: float = 900.0,
    cwd: Optional[Path] = None,
    stream_config: Optional[TurnStreamConfig] = None,
    profile: Optional[RepoProfile] = None,
) -> str:
    """Dispatch a Gate 1 phase checkpoint turn and return the verified checkpoint SHA."""
    work_dir, prof, track_dir = _resolve_context(track_name, cwd=cwd, profile=profile)
    model = checkpoint_model or DEFAULT_CHECKPOINT_MODEL
    log_file = track_dir / "logs" / f"phase-{phase_num}-checkpoint.log"
    base_sha = verify_git_commit("HEAD", work_dir)

    prompt = generate_turn_prompt(
        track_name,
        phase_num,
        task_num=None,
        mode=PromptMode.CHECKPOINT,
        unattended=True,
        cwd=work_dir,
        profile=prof,
    )
    ret, _stdout, stderr = run_agy_turn(
        prompt,
        mode="auto",
        model=model,
        timeout=timeout,
        cwd=work_dir,
        log_file=log_file,
        stream_config=stream_config,
    )
    if ret != 0:
        raise ProcessExecutionError(
            f"Gate 1 checkpoint turn failed with exit code {ret}: {stderr.strip()}"
        )

    is_clean, dirty_files = check_working_tree_cleanliness(work_dir, path_rules=prof.paths)
    if not is_clean:
        raise GitTreeDirtyError(
            f"Working tree contains uncommitted changes after Gate 1 checkpoint: "
            f"{', '.join(dirty_files)}"
        )

    return verify_checkpoint_commit_and_notes(
        phase_num=phase_num,
        plan_path=track_dir / "plan.md",
        cwd=work_dir,
        base_sha=base_sha,
    )


def dispatch_gate2_review(
    track_name: str,
    phase_num: int,
    review_model: Optional[str] = None,
    timeout: float = 900.0,
    cwd: Optional[Path] = None,
    brain_dir: Optional[Path] = None,
    stream_config: Optional[TurnStreamConfig] = None,
    profile: Optional[RepoProfile] = None,
) -> ReviewResult:
    """Dispatch a Gate 2 review turn with NDJSON-first conversation capture and stale guard."""
    work_dir, prof, track_dir = _resolve_context(track_name, cwd=cwd, profile=profile)
    model = review_model or DEFAULT_REVIEW_MODEL
    log_file = track_dir / "logs" / f"phase-{phase_num}-review.log"
    report_path = track_dir / f"phase-{phase_num}-review.md"

    prior_mtime_ns: Optional[int] = None
    if report_path.is_file():
        try:
            prior_mtime_ns = report_path.stat().st_mtime_ns
        except OSError:
            prior_mtime_ns = None

    prior_log_ino: Optional[int] = None
    prior_log_size: int = 0
    if log_file.is_file():
        try:
            log_st = log_file.stat()
            prior_log_ino = log_st.st_ino
            prior_log_size = log_st.st_size
        except OSError:
            prior_log_ino = None
            prior_log_size = 0

    before_dirs = snapshot_brain_dirs(
        brain_dir=brain_dir,
        default_brain_dir=prof.models.default_brain_dir,
    )
    start_ts = time.time()

    prompt = generate_turn_prompt(
        track_name,
        phase_num,
        mode=PromptMode.REVIEW,
        report_path=report_path,
        cwd=work_dir,
        profile=prof,
    )
    ret, stdout, stderr = run_agy_turn(
        prompt,
        mode="auto",
        model=model,
        timeout=timeout,
        cwd=work_dir,
        log_file=log_file,
        stream_config=stream_config,
    )
    log_offset = 0
    if prior_log_ino is not None and log_file.is_file():
        try:
            cur_log_st = log_file.stat()
            if cur_log_st.st_ino == prior_log_ino and cur_log_st.st_size >= prior_log_size:
                log_offset = prior_log_size
        except OSError:
            log_offset = 0
    conv_id = extract_conversation_id_from_log(
        log_file, start_offset=log_offset
    ) or capture_conversation_id(
        before_dirs,
        brain_dir=brain_dir,
        min_mtime=start_ts - 2.0,
        default_brain_dir=prof.models.default_brain_dir,
    )
    if ret != 0:
        raise ProcessExecutionError(
            f"Gate 2 review turn failed with exit code {ret}: {stderr.strip()}"
        )

    report_text: Optional[str] = None
    if report_path.is_file():
        try:
            st = report_path.stat()
            if st.st_size > 0 and (prior_mtime_ns is None or st.st_mtime_ns != prior_mtime_ns):
                candidate = report_path.read_text(encoding="utf-8")
                if candidate.strip():
                    report_text = candidate
        except OSError:
            report_text = None

    if report_text is None:
        if stdout and stdout.strip():
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(stdout, encoding="utf-8")
            report_text = stdout
        else:
            raise ProcessExecutionError(
                f"Gate 2 review produced no report at {report_path} and empty stdout."
            )

    has_crit_high, findings = parse_review_severity(
        report_text,
        severity_pattern=prof.supervisor.review_severity_pattern,
    )
    return ReviewResult(
        report_path=report_path,
        conversation_id=conv_id,
        has_critical_or_high=has_crit_high,
        findings=findings,
        exit_code=2 if has_crit_high else 0,
    )
