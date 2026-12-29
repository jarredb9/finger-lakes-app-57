"""Portable `conductor-auto` CLI entrypoint and phase execution router."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
from typing import Optional, Sequence

from conductor_tools.git_scope import (
    resolve_repo_root,
    resolve_track_dir,
)
from conductor_tools.models import (
    ConductorError,
    GitTreeDirtyError,
    PhaseInfo,
    PlanInvariantError,
    ProcessExecutionError,
    ReviewResult,
    SupervisorInvariantError,
    TaskInfo,
    TurnStreamConfig,
)
from conductor_tools.orchestrator import (
    dispatch_gate1_checkpoint,
    dispatch_gate2_review,
    dispatch_tier1_planning,
    dispatch_tier2_execution,
    format_gate2_skip_reason,
    should_skip_gate2_review,
    should_skip_tier1_plan,
)
from conductor_tools.parser import (
    get_active_phase,
    get_active_track,
    get_pending_tasks,
    parse_track_plan,
)
from conductor_tools.process import (
    DEFAULT_CHECKPOINT_MODEL,
    DEFAULT_EXEC_MODEL,
    DEFAULT_MODEL_FAMILY,
    DEFAULT_PLAN_MODEL,
    DEFAULT_REPAIR_MODEL,
    DEFAULT_REVIEW_MODEL,
    format_resume_command,
    parse_timeout,
    resolve_model_config,
)
from conductor_tools.profile import (
    RepoProfile,
    load_repo_profile,
)
from conductor_tools.streaming import (
    BRAIN_DIR_ENV_VAR,
    DEFAULT_BRAIN_DIR,
    DualLogger,
    resolve_brain_dir,
)
from conductor_tools.supervisor import (
    check_working_tree_cleanliness,
)

__all__ = [
    "BRAIN_DIR_ENV_VAR",
    "ConductorError",
    "DEFAULT_BRAIN_DIR",
    "DEFAULT_CHECKPOINT_MODEL",
    "DEFAULT_EXEC_MODEL",
    "DEFAULT_MODEL_FAMILY",
    "DEFAULT_PLAN_MODEL",
    "DEFAULT_REPAIR_MODEL",
    "DEFAULT_REVIEW_MODEL",
    "DualLogger",
    "GitTreeDirtyError",
    "PhaseInfo",
    "PlanInvariantError",
    "ProcessExecutionError",
    "RepoProfile",
    "ReviewResult",
    "SupervisorInvariantError",
    "TaskInfo",
    "TurnStreamConfig",
    "build_parser",
    "check_working_tree_cleanliness",
    "dispatch_gate1_checkpoint",
    "dispatch_gate2_review",
    "dispatch_tier1_planning",
    "dispatch_tier2_execution",
    "format_gate2_skip_reason",
    "format_resume_command",
    "get_active_phase",
    "get_active_track",
    "get_pending_tasks",
    "load_repo_profile",
    "main",
    "parse_args",
    "parse_timeout",
    "parse_track_plan",
    "resolve_brain_dir",
    "resolve_model_config",
    "resolve_repo_root",
    "resolve_track_dir",
    "should_skip_gate2_review",
    "should_skip_tier1_plan",
]

_MED_LOW_SEVERITY_RE: re.Pattern[str] = re.compile(
    r"^###\s+\[?(Medium|Low)(?:\]|(?=$|[\s:]))",
    re.MULTILINE | re.IGNORECASE,
)


def build_parser() -> argparse.ArgumentParser:
    """Build and return the argument parser for `conductor-auto`."""
    arg_parser = argparse.ArgumentParser(
        description="Autonomous multi-task track execution runner for Conductor tracks.",
    )
    # Allow negative duration tokens (e.g. `--timeout -10s`) to parse as values so
    # startup validation emits a timestamped error rather than an argparse flag error.
    arg_parser._negative_number_matcher = re.compile(  # type: ignore[attr-defined]
        r"^-\d+(?:\.\d+)?[smhSMH]?$|^-\.\d+[smhSMH]?$"
    )
    arg_parser.add_argument(
        "track",
        nargs="?",
        default=None,
        help="Track name or path (defaults to active track in tracks.md)",
    )
    arg_parser.add_argument(
        "-C",
        "--repo-root",
        dest="repo_root",
        type=str,
        default=None,
        help="Repository root containing conductor/ (defaults to cwd discovery)",
    )
    arg_parser.add_argument(
        "--brain-dir",
        dest="brain_dir",
        type=str,
        default=None,
        help="Override Antigravity brain directory for conversation discovery",
    )
    arg_parser.add_argument(
        "--phase",
        type=int,
        default=None,
        help="Target phase number (>= 1)",
    )
    arg_parser.add_argument(
        "--task",
        type=int,
        default=None,
        help="Target single task number (>= 1; stops before Gate 1/Gate 2)",
    )
    arg_parser.add_argument(
        "--force-plan",
        action="store_true",
        default=False,
        help="Force Tier 1 planning even if a cached blueprint exists or task is docs-exempt",
    )
    arg_parser.add_argument(
        "--skip-plan",
        action="store_true",
        default=False,
        help="Skip Tier 1 planning and dispatch direct Tier 2 execution",
    )
    arg_parser.add_argument(
        "--auto-recover",
        action="store_true",
        default=False,
        help="Allow bounded recovery/repair turns when working tree is dirty or verification fails",
    )
    arg_parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Preview planned dispatches without running turns or writing runner logs",
    )
    arg_parser.add_argument(
        "--timeout",
        type=str,
        default=None,
        help="Per-turn timeout (e.g. '20m', '120s', '900'; defaults to RepoProfile supervisor setting)",
    )
    arg_parser.add_argument(
        "--heartbeat",
        type=str,
        default=None,
        help="Heartbeat interval (e.g. '15s', '0' to disable; defaults to RepoProfile supervisor setting)",
    )
    arg_parser.add_argument(
        "--model-family",
        type=str,
        default=None,
        help="Override model family prefix for all roles",
    )
    arg_parser.add_argument(
        "--plan-model",
        type=str,
        default=None,
        help="Override model for Tier 1 planning turns",
    )
    arg_parser.add_argument(
        "--exec-model",
        type=str,
        default=None,
        help="Override model for Tier 2 execution turns",
    )
    arg_parser.add_argument(
        "--repair-model",
        type=str,
        default=None,
        help="Override model for bounded Tier 2 verification repair turns",
    )
    arg_parser.add_argument(
        "--checkpoint-model",
        type=str,
        default=None,
        help="Override model for Gate 1 checkpoint turns",
    )
    arg_parser.add_argument(
        "--review-model",
        type=str,
        default=None,
        help="Override model for Gate 2 review turns",
    )
    arg_parser.add_argument(
        "--no-review",
        action="store_true",
        default=False,
        help="Skip Gate 2 phase review after Gate 1 checkpoint",
    )
    arg_parser.add_argument(
        "--force-review",
        action="store_true",
        default=False,
        help="Force Gate 2 review even on documentation-only phases",
    )
    arg_parser.add_argument(
        "--review-only",
        action="store_true",
        default=False,
        help="Skip task execution and Gate 1 checkpoint, dispatching only Gate 2 review",
    )
    return arg_parser


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    """Parse CLI arguments for `conductor-auto`."""
    return build_parser().parse_args(list(argv) if argv is not None else None)


def _resolve_timing(
    raw_timeout: Optional[str],
    raw_heartbeat: Optional[str],
    profile: RepoProfile,
) -> tuple[float, float]:
    """Resolve `(timeout_sec, heartbeat_sec)` from CLI overrides or `profile.supervisor`."""
    timeout_sec = (
        parse_timeout(raw_timeout)
        if raw_timeout is not None
        else float(profile.supervisor.default_timeout_seconds)
    )
    heartbeat_sec = (
        parse_timeout(raw_heartbeat)
        if raw_heartbeat is not None
        else float(profile.supervisor.default_heartbeat_interval)
    )
    return timeout_sec, heartbeat_sec


def _select_active_phase(
    phases: dict[int, PhaseInfo],
    *,
    review_only: bool,
    target_phase: Optional[int],
) -> Optional[PhaseInfo]:
    """Select the target `PhaseInfo` for execution or `--review-only` dispatch."""
    if review_only:
        if target_phase is not None:
            return phases.get(target_phase)
        checkpointed = [
            phases[num]
            for num in sorted(phases.keys())
            if phases[num].checkpoint_sha
        ]
        if checkpointed:
            return checkpointed[-1]
        return get_active_phase(phases)
    return get_active_phase(phases, target_phase=target_phase)


def _resolve_pending_tasks(
    active_phase: PhaseInfo,
    target_task: Optional[int],
) -> Optional[list[TaskInfo]]:
    """Resolve pending tasks for `active_phase`, failing fast if `--task` targets a checkpoint."""
    if target_task is not None:
        matched = next(
            (t for t in active_phase.tasks if t.task_num == target_task),
            None,
        )
        if matched is not None and matched.is_checkpoint:
            raise ConductorError(
                f"Task {target_task} in Phase {active_phase.phase_num} is a phase checkpoint task "
                f"('{matched.description}'). Cannot target a checkpoint with --task; "
                "omit --task so Gate 1 runs automatically at phase end."
            )

    pending = list(get_pending_tasks(active_phase))
    if target_task is not None:
        filtered = [t for t in pending if t.task_num == target_task]
        return filtered if filtered else None

    non_checkpoint_pending = [t for t in pending if not t.is_checkpoint]
    if not non_checkpoint_pending and active_phase.checkpoint_sha:
        return None
    return pending


def _dispatch_gate2(
    *,
    track_name: str,
    phase_num: int,
    review_model: str,
    timeout_sec: float,
    repo_root: Path,
    brain_dir: Path,
    stream_cfg: TurnStreamConfig,
    profile: RepoProfile,
    logger: DualLogger,
) -> int:
    """Dispatch Gate 2 review and map review outcome to exit code `0`, `1`, or `2`."""
    logger.log_banner(
        f"Gate 2: Phase {phase_num} Review",
        f"Model: {review_model}",
    )
    try:
        review_result = dispatch_gate2_review(
            track_name=track_name,
            phase_num=phase_num,
            review_model=review_model,
            timeout=timeout_sec,
            cwd=repo_root,
            brain_dir=brain_dir,
            stream_config=stream_cfg,
            profile=profile,
        )
    except ConductorError as err:
        logger.log_error(f"Gate 2 Review Error: {err}")
        return 1
    except Exception as err:
        logger.log_error(f"Unexpected Gate 2 error: {err}")
        return 1

    if review_result.has_critical_or_high or review_result.exit_code == 2:
        logger.log_banner(
            f"REVIEW BLOCKED: Critical/High findings in Phase {phase_num}",
            f"Report: {review_result.report_path}",
        )
        for finding in review_result.findings:
            logger.log_error(f"Finding: {finding}")
        resume_cmd = format_resume_command(review_result.conversation_id, phase_num)
        logger.log_error(f"To resume and apply review fixes, run: {resume_cmd}")
        return 2

    med_low_findings: tuple[str, ...] = ()
    if review_result.report_path.is_file():
        try:
            report_text = review_result.report_path.read_text(encoding="utf-8")
            med_low_findings = tuple(
                stripped
                for line in report_text.splitlines()
                if (stripped := line.strip()) and _MED_LOW_SEVERITY_RE.match(stripped)
            )
        except OSError:
            med_low_findings = ()

    if med_low_findings:
        logger.log_status(
            f"Phase {phase_num} review passed with non-blocking Medium/Low suggestions "
            f"(see {review_result.report_path})."
        )
        for finding in med_low_findings:
            logger.log_status(f"Suggestion: {finding}")
        resume_cmd = format_resume_command(review_result.conversation_id, phase_num)
        logger.log_status(f"To resume and apply review suggestions, run: {resume_cmd}")
    else:
        logger.log_status(
            f"Phase {phase_num} review passed cleanly (see {review_result.report_path})."
        )
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for `conductor-auto`."""
    logger = DualLogger(log_file=None)
    args = parse_args(argv)

    # Stage 1: Startup flag validation
    if args.review_only and args.no_review:
        logger.log_error("Cannot combine --review-only with --no-review.")
        return 1
    if args.phase is not None and args.phase <= 0:
        logger.log_error(
            f"Invalid --phase value '{args.phase}': must be a positive integer >= 1."
        )
        return 1
    if args.task is not None and args.task <= 0:
        logger.log_error(
            f"Invalid --task value '{args.task}': must be a positive integer >= 1."
        )
        return 1
    if args.timeout is not None:
        try:
            parsed_timeout = parse_timeout(args.timeout)
            if parsed_timeout <= 0:
                raise ValueError("timeout must be positive")
        except ValueError as err:
            logger.log_error(f"Invalid --timeout value '{args.timeout}': {err}")
            return 1
    if args.heartbeat is not None:
        try:
            parsed_heartbeat = parse_timeout(args.heartbeat)
            if parsed_heartbeat < 0:
                raise ValueError("heartbeat must be non-negative")
        except ValueError as err:
            logger.log_error(f"Invalid --heartbeat value '{args.heartbeat}': {err}")
            return 1

    try:
        repo_root = resolve_repo_root(args.repo_root, script_path=Path(__file__))
        profile = load_repo_profile(repo_root=repo_root)
    except ConductorError as err:
        logger.log_error(str(err))
        return 1

    timeout_sec, heartbeat_sec = _resolve_timing(args.timeout, args.heartbeat, profile)
    models = resolve_model_config(args=args, profile=profile)
    brain_dir = resolve_brain_dir(
        brain_dir=args.brain_dir,
        default_brain_dir=profile.models.default_brain_dir,
    )

    # Stage 2: Track, phase & task resolution
    raw_track = args.track or get_active_track(repo_root, planning=profile.planning)
    if not raw_track:
        logger.log_error("No active track found and no track specified.")
        return 1

    track_dir = resolve_track_dir(raw_track, repo_root, planning=profile.planning)
    if track_dir is None or not (track_dir / "plan.md").is_file():
        missing_target = track_dir / "plan.md" if track_dir is not None else raw_track
        logger.log_error(f"Track plan not found at {missing_target}")
        return 1

    track_name = track_dir.name
    re_resolved = resolve_track_dir(track_name, repo_root, planning=profile.planning)
    dispatch_track_ref = (
        track_name
        if re_resolved is not None and re_resolved == track_dir
        else str(track_dir)
    )
    track_plan = parse_track_plan(track_dir, track_name=track_name)
    phases = track_plan.phases

    active_phase = _select_active_phase(
        phases,
        review_only=args.review_only,
        target_phase=args.phase,
    )
    if active_phase is None:
        logger.log_status(
            f"All phases complete or phase {args.phase} not found in track {track_name}."
        )
        return 0

    pending_tasks: list[TaskInfo] = []
    if not args.review_only:
        try:
            resolved_pending = _resolve_pending_tasks(active_phase, args.task)
        except ConductorError as err:
            logger.log_error(str(err))
            return 1
        if resolved_pending is None:
            logger.log_status(f"No pending tasks in phase {active_phase.phase_num}.")
            return 0
        pending_tasks = resolved_pending

    # Stage 3: Runner log, banner & pre-flight cleanliness gate
    logger.log_file = (
        None if args.dry_run else (track_dir / "logs" / "conductor-auto.log")
    )
    stream_cfg = TurnStreamConfig(
        stream=True,
        logger=logger,
        heartbeat_interval=heartbeat_sec,
    )
    logger.log_banner(
        f"Conductor Auto: {track_name} (Phase {active_phase.phase_num})",
        (
            f"Family: {models['family']} | plan={models['plan']} | exec={models['exec']} "
            f"| repair={models['repair']} | checkpoint={models['checkpoint']} | review={models['review']}"
        ),
    )

    if not args.dry_run and (repo_root / ".git").exists():
        try:
            is_clean, dirty_files = check_working_tree_cleanliness(
                cwd=repo_root,
                path_rules=profile.paths,
            )
        except ConductorError as err:
            logger.log_error(f"Pre-flight git cleanliness check failed: {err}")
            return 1
        if not is_clean:
            logger.log_error(
                "Pre-flight check failed: working tree contains uncommitted or untracked "
                f"changes ({', '.join(dirty_files)}). Commit, stash, or clean these files "
                "before running conductor-auto."
            )
            return 1

    # Stage 4: Execution loop, Gate 1 checkpoint & Gate 2 review
    if args.review_only:
        if args.dry_run:
            logger.log_status(
                f"[DRY-RUN] Would dispatch Gate 2 review with model {models['review']}"
            )
            return 0
        return _dispatch_gate2(
            track_name=dispatch_track_ref,
            phase_num=active_phase.phase_num,
            review_model=models["review"],
            timeout_sec=timeout_sec,
            repo_root=repo_root,
            brain_dir=brain_dir,
            stream_cfg=stream_cfg,
            profile=profile,
            logger=logger,
        )

    for task in pending_tasks:
        if task.is_checkpoint:
            logger.log_status(
                f"Phase {active_phase.phase_num} reached checkpoint task {task.task_num}. "
                "Stopping task execution loop."
            )
            break

        skip_t1 = should_skip_tier1_plan(
            task,
            force_plan=args.force_plan,
            skip_plan=args.skip_plan,
        )
        if args.dry_run:
            if skip_t1:
                logger.log_status(
                    f"[DRY-RUN] Would skip Tier 1 planning for Phase {active_phase.phase_num} "
                    f"Task {task.task_num} (exempt: docs / --skip-plan): {task.description}"
                )
            else:
                logger.log_status(
                    f"[DRY-RUN] Would dispatch Tier 1 planning for Phase {active_phase.phase_num} "
                    f"Task {task.task_num} with model {models['plan']}: {task.description}"
                )
            logger.log_status(
                f"[DRY-RUN] Would dispatch Tier 2 execution with model {models['exec']}"
            )
            continue

        try:
            if skip_t1:
                logger.log_status(
                    f"Skipping Tier 1 planning for Phase {active_phase.phase_num} "
                    f"Task {task.task_num} (direct execution fast-path)."
                )
            else:
                logger.log_status(
                    f"Dispatching Tier 1 planning for Phase {active_phase.phase_num} "
                    f"Task {task.task_num}: {task.description}"
                )
                dispatch_tier1_planning(
                    track_name=dispatch_track_ref,
                    phase_num=active_phase.phase_num,
                    task_num=task.task_num,
                    plan_model=models["plan"],
                    force_plan=args.force_plan,
                    timeout=timeout_sec,
                    cwd=repo_root,
                    stream_config=stream_cfg,
                    profile=profile,
                )

            logger.log_status(
                f"Dispatching Tier 2 execution for Phase {active_phase.phase_num} "
                f"Task {task.task_num}: {task.description}"
            )
            dispatch_tier2_execution(
                track_name=dispatch_track_ref,
                phase_num=active_phase.phase_num,
                task_num=task.task_num,
                exec_model=models["exec"],
                repair_model=models["repair"],
                auto_recover=args.auto_recover,
                timeout=timeout_sec,
                cwd=repo_root,
                skip_plan=skip_t1,
                stream_config=stream_cfg,
                profile=profile,
            )
        except ConductorError as err:
            logger.log_error(f"Conductor Auto Error: {err}")
            return 1
        except Exception as err:
            logger.log_error(f"Unexpected error: {err}")
            return 1

    if args.task is not None:
        return 0

    skip_g2 = should_skip_gate2_review(
        active_phase,
        no_review=args.no_review,
        force_review=args.force_review,
    )
    if args.dry_run:
        logger.log_status(
            f"[DRY-RUN] Would dispatch Gate 1 checkpoint with model {models['checkpoint']}"
        )
        if not skip_g2:
            logger.log_status(
                f"[DRY-RUN] Would dispatch Gate 2 review with model {models['review']}"
            )
        else:
            logger.log_status(
                "[DRY-RUN] Would skip Gate 2 review for "
                f"{format_gate2_skip_reason(active_phase.phase_num, args.no_review)}"
            )
        return 0

    logger.log_banner(
        f"Gate 1: Phase {active_phase.phase_num} Checkpoint",
        f"Model: {models['checkpoint']}",
    )
    try:
        cp_sha = dispatch_gate1_checkpoint(
            track_name=dispatch_track_ref,
            phase_num=active_phase.phase_num,
            checkpoint_model=models["checkpoint"],
            timeout=timeout_sec,
            cwd=repo_root,
            stream_config=stream_cfg,
            profile=profile,
        )
        logger.log_status(f"Gate 1 checkpoint verified (SHA: {cp_sha}).")
    except ConductorError as err:
        logger.log_error(f"Gate 1 Checkpoint Error: {err}")
        return 1
    except Exception as err:
        logger.log_error(f"Unexpected Gate 1 error: {err}")
        return 1

    if skip_g2:
        logger.log_status(
            "Skipping Gate 2 review for "
            f"{format_gate2_skip_reason(active_phase.phase_num, args.no_review)}. "
            "Halting at phase boundary."
        )
        return 0

    return _dispatch_gate2(
        track_name=dispatch_track_ref,
        phase_num=active_phase.phase_num,
        review_model=models["review"],
        timeout_sec=timeout_sec,
        repo_root=repo_root,
        brain_dir=brain_dir,
        stream_cfg=stream_cfg,
        profile=profile,
        logger=logger,
    )


if __name__ == "__main__":
    raise SystemExit(main())
