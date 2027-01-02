"""Unit tests for `conductor_tools.orchestrator` turn dispatchers and skip-gate predicates."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from conductor_tools import (
    git_scope,
    models,
    parser,
    process,
    streaming,
    supervisor,
    templates,
)
import conductor_tools.orchestrator as orchestrator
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
from conductor_tools.profile import ModelsProfile, RepoProfile, SupervisorProfile
from conductor_tools.streaming import DualLogger


_DEFAULT_PLAN_MD = """# Demo Track Plan

## Phase 1: Core Feature
- [ ] Task: Write failing unit tests for widget (TDD Red phase)
    - [ ] Add `tests/test_widget.py`
- [ ] Task: Implement widget (TDD Green phase)
    - [ ] Implement `src/widget.py`
- [ ] Task: Conductor - User Manual Verification 'Phase 1: Core Feature' (Protocol in workflow.md)
"""


def _create_synthetic_track(
    root: Path,
    track_name: str = "demo",
    plan_md: str = _DEFAULT_PLAN_MD,
    *,
    with_spec: bool = True,
    with_task_plan: tuple[int, int, str] | None = None,
) -> Path:
    """Create a self-contained synthetic track under `root/conductor/tracks/<track_name>`."""
    track_dir = root / "conductor" / "tracks" / track_name
    track_dir.mkdir(parents=True, exist_ok=True)
    (track_dir / "plan.md").write_text(plan_md, encoding="utf-8")
    if with_spec:
        (track_dir / "spec.md").write_text(
            "# Demo Specification\n\nImplement widget.\n", encoding="utf-8"
        )
    if with_task_plan is not None:
        phase_num, task_num, content = with_task_plan
        (track_dir / f"phase-{phase_num}-task-{task_num}-plan.md").write_text(
            content, encoding="utf-8"
        )
    return track_dir


def _init_git_repo(root: Path, commit_msg: str = "chore: initial commit") -> str:
    """Initialize a minimal temporary git repository and return the initial commit SHA."""
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True, text=True)
    subprocess.run(
        ["git", "commit", "-m", commit_msg],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    res = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


def _make_task(
    task_num: int = 1,
    description: str = "Implement feature",
    *,
    status: str = "pending",
    status_char: str = " ",
    is_checkpoint: bool = False,
    commit_sha: str | None = None,
    exempt: str | None = None,
) -> TaskInfo:
    return TaskInfo(
        task_num=task_num,
        description=description,
        status=status,
        status_char=status_char,
        is_checkpoint=is_checkpoint,
        commit_sha=commit_sha,
        exempt=exempt,
    )


def _make_phase(
    phase_num: int = 1,
    name: str = "Phase 1",
    tasks: tuple[TaskInfo, ...] = (),
) -> PhaseInfo:
    return PhaseInfo(
        phase_num=phase_num,
        name=name,
        tasks=tasks,
    )


class TestOrchestratorModuleContract(unittest.TestCase):
    """Verify shared model/helper identity and in-process prompt generation purity."""

    def test_shared_models_and_exceptions_are_identical(self) -> None:
        self.assertIs(orchestrator.ConductorError, models.ConductorError)
        self.assertIs(orchestrator.PlanInvariantError, models.PlanInvariantError)
        self.assertIs(orchestrator.ProcessExecutionError, models.ProcessExecutionError)
        self.assertIs(orchestrator.SupervisorInvariantError, models.SupervisorInvariantError)
        self.assertIs(orchestrator.GitTreeDirtyError, models.GitTreeDirtyError)
        self.assertIs(orchestrator.PromptMode, models.PromptMode)
        self.assertIs(orchestrator.ReviewResult, models.ReviewResult)
        self.assertIs(orchestrator.TurnStreamConfig, models.TurnStreamConfig)

    def test_shared_process_templates_supervisor_streaming_parser_helpers(self) -> None:
        self.assertIs(orchestrator.DEFAULT_PLAN_MODEL, process.DEFAULT_PLAN_MODEL)
        self.assertIs(orchestrator.DEFAULT_EXEC_MODEL, process.DEFAULT_EXEC_MODEL)
        self.assertIs(orchestrator.DEFAULT_REPAIR_MODEL, process.DEFAULT_REPAIR_MODEL)
        self.assertIs(orchestrator.DEFAULT_CHECKPOINT_MODEL, process.DEFAULT_CHECKPOINT_MODEL)
        self.assertIs(orchestrator.DEFAULT_REVIEW_MODEL, process.DEFAULT_REVIEW_MODEL)
        self.assertIs(orchestrator.run_agy_turn, process.run_agy_turn)

        self.assertIs(orchestrator.generate_turn_prompt, templates.generate_turn_prompt)
        self.assertIs(orchestrator.build_review_prompt, templates.build_review_prompt)

        self.assertIs(orchestrator.check_plan_cache, supervisor.check_plan_cache)
        self.assertIs(
            orchestrator.assert_post_plan_invariants, supervisor.assert_post_plan_invariants
        )
        self.assertIs(
            orchestrator.check_working_tree_cleanliness,
            supervisor.check_working_tree_cleanliness,
        )
        self.assertIs(orchestrator.verify_task_execution, supervisor.verify_task_execution)
        self.assertIs(
            orchestrator.audit_git_commit_and_notes, supervisor.audit_git_commit_and_notes
        )
        self.assertIs(
            orchestrator.verify_checkpoint_commit_and_notes,
            supervisor.verify_checkpoint_commit_and_notes,
        )
        self.assertIs(
            orchestrator.revert_false_task_completion,
            supervisor.revert_false_task_completion,
        )

        self.assertIs(orchestrator.snapshot_brain_dirs, streaming.snapshot_brain_dirs)
        self.assertIs(orchestrator.capture_conversation_id, streaming.capture_conversation_id)
        self.assertIs(
            orchestrator.extract_conversation_id_from_log,
            streaming.extract_conversation_id_from_log,
        )

        self.assertIs(orchestrator.parse_track_plan, parser.parse_track_plan)
        self.assertIs(orchestrator.parse_review_severity, parser.parse_review_severity)

        self.assertIs(orchestrator.resolve_repo_root, git_scope.resolve_repo_root)
        self.assertIs(orchestrator.resolve_track_dir, git_scope.resolve_track_dir)
        self.assertIs(orchestrator.verify_git_commit, git_scope.verify_git_commit)

    def test_in_process_prompt_generation_never_spawns_generate_prompt_subprocess(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synthetic_track(root, "demo")
            self.assertFalse((root / "conductor" / "profile.toml").exists())

            seen_prompts: list[str] = []
            real_subprocess_run = subprocess.run
            spawned_cmds: list[object] = []

            def spy_subprocess_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
                spawned_cmds.append(args[0] if args else kwargs.get("args"))
                return real_subprocess_run(*args, **kwargs)

            def fake_run_agy_turn(prompt: str, *args: object, **kwargs: object) -> tuple[int, str, str]:
                seen_prompts.append(prompt)
                return (0, "## Review\n### Medium: Looks good\n", "")

            brain_dir = root / "brain"
            brain_dir.mkdir()

            with (
                patch.object(subprocess, "run", side_effect=spy_subprocess_run),
                patch.object(orchestrator, "run_agy_turn", side_effect=fake_run_agy_turn),
                patch.object(
                    orchestrator,
                    "check_plan_cache",
                    return_value=(False, root / "conductor" / "tracks" / "demo" / "phase-1-task-1-plan.md"),
                ),
                patch.object(orchestrator, "assert_post_plan_invariants", return_value=None),
                patch.object(orchestrator, "verify_git_commit", return_value="abc1234"),
                patch.object(
                    orchestrator, "check_working_tree_cleanliness", return_value=(True, ())
                ),
                patch.object(
                    orchestrator, "verify_checkpoint_commit_and_notes", return_value="def5678"
                ),
            ):
                orchestrator.dispatch_tier1_planning("demo", 1, 1, cwd=root)
                orchestrator.dispatch_recovery_turn("demo", 1, 1, cwd=root)
                orchestrator.dispatch_verification_repair_turn(
                    "demo", 1, 1, error_message="Assertion failed", cwd=root
                )
                orchestrator.dispatch_gate1_checkpoint("demo", 1, cwd=root)
                orchestrator.dispatch_gate2_review("demo", 1, cwd=root, brain_dir=brain_dir)

            self.assertEqual(len(seen_prompts), 5)
            for rendered in seen_prompts:
                self.assertIsInstance(rendered, str)
                self.assertTrue(rendered.strip())

            for cmd in spawned_cmds:
                self.assertNotIn("generate-prompt.py", str(cmd))


class TestSkipGatePredicates(unittest.TestCase):
    """Verify Tier 1 plan skip-gate, docs-only phase detection, and Gate 2 review skip-gate."""

    def test_should_skip_tier1_plan_matrix(self) -> None:
        docs_task = _make_task(1, "Update README [exempt: docs]", exempt="docs")
        docs_mixed_case = _make_task(2, "Update guide [exempt:  Docs ]", exempt=" Docs ")
        scripts_task = _make_task(3, "Update helper [exempt: scripts]", exempt="scripts")
        infra_task = _make_task(4, "Update CI [exempt: infra]", exempt="infra")
        tdd_task = _make_task(5, "Implement parser (TDD Green phase)", exempt=None)

        # Default flags
        self.assertTrue(orchestrator.should_skip_tier1_plan(docs_task))
        self.assertTrue(orchestrator.should_skip_tier1_plan(docs_mixed_case))
        self.assertFalse(orchestrator.should_skip_tier1_plan(scripts_task))
        self.assertFalse(orchestrator.should_skip_tier1_plan(infra_task))
        self.assertFalse(orchestrator.should_skip_tier1_plan(tdd_task))

        # force_plan=True overrides docs auto-skip and skip_plan=True
        self.assertFalse(orchestrator.should_skip_tier1_plan(docs_task, force_plan=True))
        self.assertFalse(
            orchestrator.should_skip_tier1_plan(tdd_task, force_plan=True, skip_plan=True)
        )
        self.assertFalse(
            orchestrator.should_skip_tier1_plan(docs_task, force_plan=True, skip_plan=True)
        )

        # skip_plan=True without force_plan skips every task type
        self.assertTrue(orchestrator.should_skip_tier1_plan(scripts_task, skip_plan=True))
        self.assertTrue(orchestrator.should_skip_tier1_plan(tdd_task, skip_plan=True))
        self.assertTrue(orchestrator.should_skip_tier1_plan(docs_task, skip_plan=True))

    def test_is_docs_only_phase(self) -> None:
        docs_phase = _make_phase(
            1,
            "Docs Phase",
            tasks=(
                _make_task(1, "Write docs", exempt="docs"),
                _make_task(2, "Skipped code task", status="skipped", status_char="-"),
                _make_task(3, "Checkpoint", is_checkpoint=True),
            ),
        )
        self.assertTrue(orchestrator.is_docs_only_phase(docs_phase))

        mixed_phase = _make_phase(
            2,
            "Mixed Phase",
            tasks=(
                _make_task(1, "Write docs", exempt="docs"),
                _make_task(2, "Update script", exempt="scripts"),
                _make_task(3, "Checkpoint", is_checkpoint=True),
            ),
        )
        self.assertFalse(orchestrator.is_docs_only_phase(mixed_phase))

        tdd_mixed_phase = _make_phase(
            3,
            "TDD Mixed Phase",
            tasks=(
                _make_task(1, "Write docs", exempt="docs"),
                _make_task(2, "Implement feature", exempt=None),
            ),
        )
        self.assertFalse(orchestrator.is_docs_only_phase(tdd_mixed_phase))

        checkpoint_only = _make_phase(
            4,
            "Checkpoint Only",
            tasks=(_make_task(1, "Checkpoint", is_checkpoint=True),),
        )
        self.assertFalse(orchestrator.is_docs_only_phase(checkpoint_only))
        self.assertFalse(orchestrator.is_docs_only_phase(_make_phase(5, "Empty", tasks=())))

    def test_should_skip_gate2_review_matrix(self) -> None:
        docs_phase = _make_phase(
            1,
            "Docs",
            tasks=(
                _make_task(1, "Write docs", exempt="docs"),
                _make_task(2, "Checkpoint", is_checkpoint=True),
            ),
        )
        code_phase = _make_phase(
            2,
            "Code",
            tasks=(
                _make_task(1, "Implement feature"),
                _make_task(2, "Checkpoint", is_checkpoint=True),
            ),
        )

        self.assertTrue(orchestrator.should_skip_gate2_review(docs_phase))
        self.assertFalse(orchestrator.should_skip_gate2_review(docs_phase, force_review=True))
        self.assertTrue(
            orchestrator.should_skip_gate2_review(docs_phase, no_review=True, force_review=True)
        )

        self.assertFalse(orchestrator.should_skip_gate2_review(code_phase))
        self.assertTrue(orchestrator.should_skip_gate2_review(code_phase, no_review=True))

    def test_format_gate2_skip_reason(self) -> None:
        self.assertEqual(
            orchestrator.format_gate2_skip_reason(6, no_review=True),
            "Phase 6 (--no-review)",
        )
        self.assertEqual(
            orchestrator.format_gate2_skip_reason(6, no_review=False),
            "Phase 6 (documentation-only phase; pass --force-review to override)",
        )


class TestTier1PlanningDispatch(unittest.TestCase):
    """Verify Tier 1 planning cache short-circuit, dispatch, forwarding, and failure handling."""

    def test_cache_hit_short_circuits_without_running_turn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo")
            cached_plan = track_dir / "phase-1-task-1-plan.md"

            with (
                patch.object(orchestrator, "check_plan_cache", return_value=(True, cached_plan)),
                patch.object(orchestrator, "generate_turn_prompt") as mock_gen,
                patch.object(orchestrator, "run_agy_turn") as mock_run,
                patch.object(orchestrator, "assert_post_plan_invariants") as mock_inv,
            ):
                result = orchestrator.dispatch_tier1_planning("demo", 1, 1, cwd=root)

            self.assertTrue(result)
            mock_gen.assert_not_called()
            mock_run.assert_not_called()
            mock_inv.assert_not_called()

    def test_cache_miss_happy_path_and_argument_forwarding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo")
            plan_path = track_dir / "phase-1-task-1-plan.md"
            stream_cfg = TurnStreamConfig(stream=True, heartbeat_interval=15.0)
            prof = RepoProfile()

            with (
                patch.object(
                    orchestrator, "check_plan_cache", return_value=(False, plan_path)
                ) as mock_cache,
                patch.object(
                    orchestrator, "generate_turn_prompt", return_value="PLAN PROMPT"
                ) as mock_gen,
                patch.object(
                    orchestrator, "run_agy_turn", return_value=(0, "ok", "")
                ) as mock_run,
                patch.object(orchestrator, "assert_post_plan_invariants") as mock_inv,
            ):
                result = orchestrator.dispatch_tier1_planning(
                    "demo",
                    1,
                    1,
                    plan_model="custom-plan-model",
                    force_plan=False,
                    timeout=321.0,
                    cwd=root,
                    stream_config=stream_cfg,
                    profile=prof,
                )

            self.assertTrue(result)
            mock_cache.assert_called_once()
            mock_gen.assert_called_once_with(
                "demo",
                1,
                1,
                mode=PromptMode.PLAN,
                cwd=root,
                profile=prof,
            )
            mock_run.assert_called_once()
            run_kwargs = mock_run.call_args.kwargs
            run_args = mock_run.call_args.args
            prompt_arg = run_args[0] if run_args else run_kwargs["prompt"]
            self.assertEqual(prompt_arg, "PLAN PROMPT")
            self.assertEqual(run_kwargs["mode"], "plan")
            self.assertEqual(run_kwargs["model"], "custom-plan-model")
            self.assertEqual(run_kwargs["timeout"], 321.0)
            self.assertEqual(run_kwargs["cwd"], root)
            self.assertEqual(run_kwargs["stream_config"], stream_cfg)
            self.assertTrue(
                str(run_kwargs["log_file"]).replace("\\", "/").endswith("logs/phase-1-task-1-plan.log")
            )
            mock_inv.assert_called_once_with(
                track_dir, 1, 1, cwd=root, profile=prof
            )

    def test_force_plan_forwards_to_check_plan_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo")
            plan_path = track_dir / "phase-1-task-1-plan.md"

            with (
                patch.object(
                    orchestrator, "check_plan_cache", return_value=(False, plan_path)
                ) as mock_cache,
                patch.object(orchestrator, "generate_turn_prompt", return_value="PLAN PROMPT"),
                patch.object(orchestrator, "run_agy_turn", return_value=(0, "ok", "")),
                patch.object(orchestrator, "assert_post_plan_invariants"),
            ):
                orchestrator.dispatch_tier1_planning("demo", 1, 1, force_plan=True, cwd=root)

            call_kwargs = mock_cache.call_args.kwargs
            call_args = mock_cache.call_args.args
            force_val = call_kwargs.get("force_plan", call_args[3] if len(call_args) > 3 else False)
            self.assertTrue(force_val)

    def test_nonzero_exit_raises_process_execution_error_without_invariants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo")
            plan_path = track_dir / "phase-1-task-1-plan.md"

            with (
                patch.object(orchestrator, "check_plan_cache", return_value=(False, plan_path)),
                patch.object(orchestrator, "generate_turn_prompt", return_value="PLAN PROMPT"),
                patch.object(
                    orchestrator, "run_agy_turn", return_value=(7, "", "boom stderr")
                ),
                patch.object(orchestrator, "assert_post_plan_invariants") as mock_inv,
            ):
                with self.assertRaises(ProcessExecutionError) as ctx:
                    orchestrator.dispatch_tier1_planning("demo", 1, 1, cwd=root)

            self.assertIn("7", str(ctx.exception))
            self.assertIn("boom stderr", str(ctx.exception))
            mock_inv.assert_not_called()

    def test_plan_invariant_error_propagates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo")
            plan_path = track_dir / "phase-1-task-1-plan.md"

            with (
                patch.object(orchestrator, "check_plan_cache", return_value=(False, plan_path)),
                patch.object(orchestrator, "generate_turn_prompt", return_value="PLAN PROMPT"),
                patch.object(orchestrator, "run_agy_turn", return_value=(0, "ok", "")),
                patch.object(
                    orchestrator,
                    "assert_post_plan_invariants",
                    side_effect=PlanInvariantError("blueprint empty"),
                ),
            ):
                with self.assertRaises(PlanInvariantError):
                    orchestrator.dispatch_tier1_planning("demo", 1, 1, cwd=root)


class TestRecoveryAndVerificationRepairTurns(unittest.TestCase):
    """Verify recovery turn and bounded verification repair turn dispatchers."""

    def test_dispatch_recovery_turn_happy_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synthetic_track(root, "demo")
            prof = RepoProfile()
            stream_cfg = TurnStreamConfig(stream=True)

            with (
                patch.object(
                    orchestrator, "generate_turn_prompt", return_value="RECOVERY PROMPT"
                ) as mock_gen,
                patch.object(
                    orchestrator, "run_agy_turn", return_value=(0, "recovered", "")
                ) as mock_run,
            ):
                res = orchestrator.dispatch_recovery_turn(
                    "demo",
                    1,
                    2,
                    exec_model="custom-exec",
                    timeout=200.0,
                    cwd=root,
                    stream_config=stream_cfg,
                    profile=prof,
                )

            self.assertTrue(res)
            mock_gen.assert_called_once_with(
                "demo",
                1,
                2,
                mode=PromptMode.RECOVERY,
                cwd=root,
                profile=prof,
            )
            run_kwargs = mock_run.call_args.kwargs
            self.assertEqual(run_kwargs["mode"], "auto")
            self.assertEqual(run_kwargs["model"], "custom-exec")
            self.assertEqual(run_kwargs["timeout"], 200.0)
            self.assertEqual(run_kwargs["cwd"], root)
            self.assertEqual(run_kwargs["stream_config"], stream_cfg)
            self.assertTrue(
                str(run_kwargs["log_file"])
                .replace("\\", "/")
                .endswith("logs/phase-1-task-2-recovery.log")
            )

    def test_dispatch_recovery_turn_nonzero_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synthetic_track(root, "demo")

            with (
                patch.object(orchestrator, "generate_turn_prompt", return_value="RECOVERY PROMPT"),
                patch.object(
                    orchestrator, "run_agy_turn", return_value=(3, "", "recovery failed")
                ),
            ):
                with self.assertRaises(ProcessExecutionError) as ctx:
                    orchestrator.dispatch_recovery_turn("demo", 1, 2, cwd=root)

            self.assertIn("3", str(ctx.exception))
            self.assertIn("recovery failed", str(ctx.exception))

    def test_dispatch_verification_repair_turn_forwards_failure_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synthetic_track(root, "demo")
            prof = RepoProfile()
            stream_cfg = TurnStreamConfig(stream=True)

            with (
                patch.object(
                    orchestrator, "generate_turn_prompt", return_value="REPAIR PROMPT"
                ) as mock_gen,
                patch.object(
                    orchestrator, "run_agy_turn", return_value=(0, "repaired", "")
                ) as mock_run,
            ):
                res = orchestrator.dispatch_verification_repair_turn(
                    "demo",
                    1,
                    2,
                    error_message="Missing git notes",
                    exec_model="custom-exec",
                    timeout=180.0,
                    cwd=root,
                    stream_config=stream_cfg,
                    profile=prof,
                )

            self.assertTrue(res)
            mock_gen.assert_called_once_with(
                "demo",
                1,
                2,
                mode=PromptMode.RECOVERY,
                failure_context="Missing git notes",
                cwd=root,
                profile=prof,
            )
            run_kwargs = mock_run.call_args.kwargs
            self.assertEqual(run_kwargs["mode"], "auto")
            self.assertEqual(run_kwargs["model"], "custom-exec")
            self.assertEqual(run_kwargs["timeout"], 180.0)
            self.assertEqual(run_kwargs["cwd"], root)
            self.assertEqual(run_kwargs["stream_config"], stream_cfg)
            self.assertTrue(
                str(run_kwargs["log_file"])
                .replace("\\", "/")
                .endswith("logs/phase-1-task-2-repair.log")
            )

    def test_dispatch_verification_repair_turn_renders_in_process_with_failure_section(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synthetic_track(root, "demo")
            captured_prompts: list[str] = []

            def fake_run(prompt: str, *args: object, **kwargs: object) -> tuple[int, str, str]:
                captured_prompts.append(prompt)
                return (0, "ok", "")

            with patch.object(orchestrator, "run_agy_turn", side_effect=fake_run):
                orchestrator.dispatch_verification_repair_turn(
                    "demo",
                    1,
                    1,
                    error_message="Exact audit error: missing Rationale field",
                    cwd=root,
                )

            self.assertEqual(len(captured_prompts), 1)
            rendered = captured_prompts[0]
            self.assertIn("Recover uncommitted changes", rendered)
            self.assertIn("## Post-Turn Verification / Audit Failure (Bounded Repair)", rendered)
            self.assertIn("Exact audit error: missing Rationale field", rendered)

    def test_dispatch_verification_repair_turn_nonzero_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synthetic_track(root, "demo")

            with (
                patch.object(orchestrator, "generate_turn_prompt", return_value="REPAIR PROMPT"),
                patch.object(
                    orchestrator, "run_agy_turn", return_value=(9, "", "repair crash")
                ),
            ):
                with self.assertRaises(ProcessExecutionError) as ctx:
                    orchestrator.dispatch_verification_repair_turn(
                        "demo", 1, 1, error_message="bad test", cwd=root
                    )

            self.assertIn("9", str(ctx.exception))
            self.assertIn("repair crash", str(ctx.exception))


class TestTier2ExecutionDispatch(unittest.TestCase):
    """Verify Tier 2 execution lifecycle, dirty-tree recovery, bounded repair, and rollback."""

    _COMPLETED_PLAN_MD = """# Demo Track Plan

## Phase 1: Core Feature
- [x] Task: Write failing unit tests for widget (TDD Red phase) [commit: abc1234]
- [ ] Task: Conductor - User Manual Verification 'Phase 1: Core Feature' (Protocol in workflow.md)
"""

    def test_happy_path_coordination_and_skip_plan_forwarding(self) -> None:
        for skip_plan_val in (False, True):
            with self.subTest(skip_plan=skip_plan_val), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                track_dir = _create_synthetic_track(root, "demo", plan_md=self._COMPLETED_PLAN_MD)
                stream_cfg = TurnStreamConfig(stream=True)
                prof = RepoProfile()

                with (
                    patch.object(orchestrator, "verify_git_commit", return_value="base001") as mock_base,
                    patch.object(
                        orchestrator, "generate_turn_prompt", return_value="EXEC PROMPT"
                    ) as mock_gen,
                    patch.object(
                        orchestrator, "run_agy_turn", return_value=(0, "done", "")
                    ) as mock_run,
                    patch.object(
                        orchestrator, "check_working_tree_cleanliness", return_value=(True, ())
                    ) as mock_clean,
                    patch.object(
                        orchestrator, "verify_task_execution", return_value=True
                    ) as mock_verify,
                    patch.object(
                        orchestrator, "audit_git_commit_and_notes", return_value=True
                    ) as mock_audit,
                ):
                    result = orchestrator.dispatch_tier2_execution(
                        "demo",
                        1,
                        1,
                        exec_model="custom-exec-model",
                        auto_recover=False,
                        timeout=450.0,
                        cwd=root,
                        skip_plan=skip_plan_val,
                        stream_config=stream_cfg,
                        profile=prof,
                    )

                self.assertTrue(result)
                mock_base.assert_called_once_with("HEAD", root)
                mock_gen.assert_called_once_with(
                    "demo",
                    1,
                    1,
                    mode="exec",
                    skip_plan=skip_plan_val,
                    cwd=root,
                    profile=prof,
                )
                run_kwargs = mock_run.call_args.kwargs
                self.assertEqual(run_kwargs["mode"], "auto")
                self.assertEqual(run_kwargs["model"], "custom-exec-model")
                self.assertEqual(run_kwargs["timeout"], 450.0)
                self.assertEqual(run_kwargs["cwd"], root)
                self.assertEqual(run_kwargs["stream_config"], stream_cfg)
                self.assertTrue(
                    str(run_kwargs["log_file"])
                    .replace("\\", "/")
                    .endswith("logs/phase-1-task-1-exec.log")
                )
                mock_clean.assert_called_once()
                mock_verify.assert_called_once()
                mock_audit.assert_called_once()
                audit_args = mock_audit.call_args
                self.assertEqual(
                    audit_args.kwargs.get("plan_path", audit_args.args[2] if len(audit_args.args) > 2 else None),
                    track_dir / "plan.md",
                )

    def test_nonzero_exit_and_timeout_propagate_without_cleanliness_or_revert(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synthetic_track(root, "demo", plan_md=self._COMPLETED_PLAN_MD)

            with (
                patch.object(orchestrator, "verify_git_commit", return_value="base001"),
                patch.object(orchestrator, "generate_turn_prompt", return_value="EXEC PROMPT"),
                patch.object(orchestrator, "run_agy_turn", return_value=(4, "", "exec err")),
                patch.object(orchestrator, "check_working_tree_cleanliness") as mock_clean,
                patch.object(orchestrator, "verify_task_execution") as mock_verify,
                patch.object(orchestrator, "revert_false_task_completion") as mock_revert,
            ):
                with self.assertRaises(ProcessExecutionError) as ctx:
                    orchestrator.dispatch_tier2_execution("demo", 1, 1, cwd=root)
                self.assertIn("4", str(ctx.exception))
                mock_clean.assert_not_called()
                mock_verify.assert_not_called()
                mock_revert.assert_not_called()

            with (
                patch.object(orchestrator, "verify_git_commit", return_value="base001"),
                patch.object(orchestrator, "generate_turn_prompt", return_value="EXEC PROMPT"),
                patch.object(
                    orchestrator,
                    "run_agy_turn",
                    side_effect=ProcessExecutionError("Turn timed out after 900.0s"),
                ),
                patch.object(orchestrator, "check_working_tree_cleanliness") as mock_clean,
                patch.object(orchestrator, "verify_task_execution") as mock_verify,
                patch.object(orchestrator, "revert_false_task_completion") as mock_revert,
            ):
                with self.assertRaises(ProcessExecutionError):
                    orchestrator.dispatch_tier2_execution("demo", 1, 1, cwd=root)
                mock_clean.assert_not_called()
                mock_verify.assert_not_called()
                mock_revert.assert_not_called()

    def test_dirty_tree_fail_fast_without_auto_recover(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synthetic_track(root, "demo", plan_md=self._COMPLETED_PLAN_MD)

            with (
                patch.object(orchestrator, "verify_git_commit", return_value="base001"),
                patch.object(orchestrator, "generate_turn_prompt", return_value="EXEC PROMPT"),
                patch.object(orchestrator, "run_agy_turn", return_value=(0, "ok", "")),
                patch.object(
                    orchestrator,
                    "check_working_tree_cleanliness",
                    return_value=(False, ("src/uncommitted.py",)),
                ),
                patch.object(orchestrator, "dispatch_recovery_turn") as mock_recover,
            ):
                with self.assertRaises(GitTreeDirtyError) as ctx:
                    orchestrator.dispatch_tier2_execution(
                        "demo", 1, 1, auto_recover=False, cwd=root
                    )

            self.assertIsInstance(ctx.exception, SupervisorInvariantError)
            mock_recover.assert_not_called()

    def test_dirty_tree_with_auto_recover_success_and_persistent_dirty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synthetic_track(root, "demo", plan_md=self._COMPLETED_PLAN_MD)
            stream_cfg = TurnStreamConfig(stream=True)
            prof = RepoProfile()

            # Recovery cleans tree -> proceeds to verification + audit
            with (
                patch.object(orchestrator, "verify_git_commit", return_value="base001"),
                patch.object(orchestrator, "generate_turn_prompt", return_value="EXEC PROMPT"),
                patch.object(orchestrator, "run_agy_turn", return_value=(0, "ok", "")),
                patch.object(
                    orchestrator,
                    "check_working_tree_cleanliness",
                    side_effect=[(False, ("dirty.py",)), (True, ())],
                ),
                patch.object(
                    orchestrator, "dispatch_recovery_turn", return_value=True
                ) as mock_recover,
                patch.object(orchestrator, "verify_task_execution", return_value=True) as mock_ver,
                patch.object(
                    orchestrator, "audit_git_commit_and_notes", return_value=True
                ) as mock_audit,
            ):
                res = orchestrator.dispatch_tier2_execution(
                    "demo",
                    1,
                    1,
                    exec_model="m-exec",
                    auto_recover=True,
                    timeout=111.0,
                    cwd=root,
                    stream_config=stream_cfg,
                    profile=prof,
                )

            self.assertTrue(res)
            mock_recover.assert_called_once_with(
                "demo",
                1,
                1,
                exec_model="m-exec",
                timeout=111.0,
                cwd=root,
                stream_config=stream_cfg,
                profile=prof,
            )
            mock_ver.assert_called_once()
            mock_audit.assert_called_once()

            # Recovery leaves tree dirty -> raises GitTreeDirtyError without verification
            with (
                patch.object(orchestrator, "verify_git_commit", return_value="base001"),
                patch.object(orchestrator, "generate_turn_prompt", return_value="EXEC PROMPT"),
                patch.object(orchestrator, "run_agy_turn", return_value=(0, "ok", "")),
                patch.object(
                    orchestrator,
                    "check_working_tree_cleanliness",
                    side_effect=[(False, ("dirty.py",)), (False, ("still_dirty.py",))],
                ),
                patch.object(orchestrator, "dispatch_recovery_turn", return_value=True),
                patch.object(orchestrator, "verify_task_execution") as mock_ver2,
            ):
                with self.assertRaises(GitTreeDirtyError):
                    orchestrator.dispatch_tier2_execution(
                        "demo", 1, 1, auto_recover=True, cwd=root
                    )
            mock_ver2.assert_not_called()

    def test_unmarked_or_missing_sha_plan_task_rejected_before_audit(self) -> None:
        cases = [
            (
                "unmarked",
                "# Demo\n\n## Phase 1: Core\n- [ ] Task: Write failing tests (TDD Red phase)\n",
            ),
            (
                "missing_sha",
                "# Demo\n\n## Phase 1: Core\n- [x] Task: Write failing tests (TDD Red phase)\n",
            ),
        ]
        for label, plan_md in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _create_synthetic_track(root, "demo", plan_md=plan_md)

                with (
                    patch.object(orchestrator, "verify_git_commit", return_value="base001"),
                    patch.object(orchestrator, "generate_turn_prompt", return_value="EXEC PROMPT"),
                    patch.object(orchestrator, "run_agy_turn", return_value=(0, "ok", "")),
                    patch.object(
                        orchestrator, "check_working_tree_cleanliness", return_value=(True, ())
                    ),
                    patch.object(orchestrator, "verify_task_execution", return_value=True),
                    patch.object(orchestrator, "audit_git_commit_and_notes") as mock_audit,
                    patch.object(orchestrator, "revert_false_task_completion"),
                ):
                    with self.assertRaises(SupervisorInvariantError):
                        orchestrator.dispatch_tier2_execution("demo", 1, 1, cwd=root)
                mock_audit.assert_not_called()

    def test_verification_or_audit_failure_without_auto_recover_reverts_once(self) -> None:
        for failing_hook in ("verify_task_execution", "audit_git_commit_and_notes"):
            with self.subTest(hook=failing_hook), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                track_dir = _create_synthetic_track(root, "demo", plan_md=self._COMPLETED_PLAN_MD)

                verify_side = (
                    SupervisorInvariantError("verification failed")
                    if failing_hook == "verify_task_execution"
                    else True
                )
                audit_side = (
                    SupervisorInvariantError("audit failed")
                    if failing_hook == "audit_git_commit_and_notes"
                    else True
                )

                with (
                    patch.object(orchestrator, "verify_git_commit", return_value="base001"),
                    patch.object(orchestrator, "generate_turn_prompt", return_value="EXEC PROMPT"),
                    patch.object(orchestrator, "run_agy_turn", return_value=(0, "ok", "")),
                    patch.object(
                        orchestrator, "check_working_tree_cleanliness", return_value=(True, ())
                    ),
                    patch.object(
                        orchestrator,
                        "verify_task_execution",
                        side_effect=verify_side if isinstance(verify_side, Exception) else None,
                        return_value=True,
                    ),
                    patch.object(
                        orchestrator,
                        "audit_git_commit_and_notes",
                        side_effect=audit_side if isinstance(audit_side, Exception) else None,
                        return_value=True,
                    ),
                    patch.object(orchestrator, "dispatch_verification_repair_turn") as mock_repair,
                    patch.object(
                        orchestrator, "revert_false_task_completion", return_value=True
                    ) as mock_revert,
                ):
                    with self.assertRaises(SupervisorInvariantError):
                        orchestrator.dispatch_tier2_execution(
                            "demo", 1, 1, auto_recover=False, cwd=root
                        )

                mock_repair.assert_not_called()
                mock_revert.assert_called_once_with(track_dir, 1, 1, cwd=root)

    def test_bounded_verification_repair_succeeds_in_one_turn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo", plan_md=self._COMPLETED_PLAN_MD)
            runner_log = track_dir / "logs" / "conductor-auto.log"
            err_buf = io.StringIO()
            logger = DualLogger(log_file=runner_log, stderr_stream=err_buf)
            stream_cfg = TurnStreamConfig(stream=True, logger=logger)
            prof = RepoProfile()
            repair_log_paths: list[str] = []

            real_repair = orchestrator.dispatch_verification_repair_turn

            def spy_run_agy_turn(*args: object, **kwargs: object) -> tuple[int, str, str]:
                log_file = str(kwargs.get("log_file", "")).replace("\\", "/")
                if log_file.endswith("-repair.log"):
                    repair_log_paths.append(log_file)
                return (0, "ok", "")

            with (
                patch.object(orchestrator, "verify_git_commit", return_value="base001"),
                patch.object(orchestrator, "generate_turn_prompt", return_value="PROMPT"),
                patch.object(orchestrator, "run_agy_turn", side_effect=spy_run_agy_turn),
                patch.object(
                    orchestrator, "check_working_tree_cleanliness", return_value=(True, ())
                ) as mock_clean,
                patch.object(
                    orchestrator,
                    "verify_task_execution",
                    side_effect=[SupervisorInvariantError("Red syntax error"), True],
                ) as mock_verify,
                patch.object(
                    orchestrator, "audit_git_commit_and_notes", return_value=True
                ) as mock_audit,
                patch.object(
                    orchestrator,
                    "dispatch_verification_repair_turn",
                    wraps=real_repair,
                ) as mock_repair,
                patch.object(orchestrator, "revert_false_task_completion") as mock_revert,
            ):
                res = orchestrator.dispatch_tier2_execution(
                    "demo",
                    1,
                    1,
                    exec_model="m-exec",
                    auto_recover=True,
                    timeout=222.0,
                    cwd=root,
                    stream_config=stream_cfg,
                    profile=prof,
                )

            self.assertTrue(res)
            mock_repair.assert_called_once_with(
                "demo",
                1,
                1,
                error_message="Red syntax error",
                exec_model="m-exec",
                timeout=222.0,
                cwd=root,
                stream_config=stream_cfg,
                profile=prof,
            )
            self.assertEqual(len(repair_log_paths), 1)
            self.assertTrue(repair_log_paths[0].endswith("logs/phase-1-task-1-repair.log"))
            self.assertEqual(mock_clean.call_count, 2)
            self.assertEqual(mock_verify.call_count, 2)
            mock_audit.assert_called_once()
            mock_revert.assert_not_called()
            # Bounded repair notice is routed through DualLogger (timestamped stderr + runner log)
            self.assertIn("Red syntax error", err_buf.getvalue())
            self.assertIn("dispatching 1 bounded verification repair turn", err_buf.getvalue())
            self.assertTrue(runner_log.is_file())
            self.assertIn("Red syntax error", runner_log.read_text(encoding="utf-8"))

    def test_bounded_verification_repair_uses_explicit_repair_model_when_provided(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synthetic_track(root, "demo", plan_md=self._COMPLETED_PLAN_MD)
            prof = RepoProfile()

            with (
                contextlib.redirect_stderr(io.StringIO()),
                patch.object(orchestrator, "verify_git_commit", return_value="base001"),
                patch.object(orchestrator, "generate_turn_prompt", return_value="PROMPT"),
                patch.object(orchestrator, "run_agy_turn", return_value=(0, "ok", "")),
                patch.object(
                    orchestrator, "check_working_tree_cleanliness", return_value=(True, ())
                ),
                patch.object(
                    orchestrator,
                    "verify_task_execution",
                    side_effect=[SupervisorInvariantError("Type check failed"), True],
                ),
                patch.object(
                    orchestrator, "audit_git_commit_and_notes", return_value=True
                ),
                patch.object(
                    orchestrator,
                    "dispatch_verification_repair_turn",
                    return_value=True,
                ) as mock_repair,
            ):
                res = orchestrator.dispatch_tier2_execution(
                    "demo",
                    1,
                    1,
                    exec_model="gemini-helium-high",
                    repair_model="gemini-4-neon-high",
                    auto_recover=True,
                    timeout=222.0,
                    cwd=root,
                    profile=prof,
                )

            self.assertTrue(res)
            mock_repair.assert_called_once_with(
                "demo",
                1,
                1,
                error_message="Type check failed",
                exec_model="gemini-4-neon-high",
                timeout=222.0,
                cwd=root,
                stream_config=None,
                profile=prof,
            )

    def test_post_repair_dirty_tree_raises_and_reverts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo", plan_md=self._COMPLETED_PLAN_MD)
            stderr_buf = io.StringIO()

            with (
                contextlib.redirect_stderr(stderr_buf),
                patch.object(orchestrator, "verify_git_commit", return_value="base001"),
                patch.object(orchestrator, "generate_turn_prompt", return_value="EXEC PROMPT"),
                patch.object(orchestrator, "run_agy_turn", return_value=(0, "ok", "")),
                patch.object(
                    orchestrator,
                    "check_working_tree_cleanliness",
                    side_effect=[(True, ()), (False, ("leftover.py",))],
                ),
                patch.object(
                    orchestrator,
                    "verify_task_execution",
                    side_effect=SupervisorInvariantError("Initial failure"),
                ) as mock_verify,
                patch.object(
                    orchestrator, "dispatch_verification_repair_turn", return_value=True
                ),
                patch.object(
                    orchestrator, "revert_false_task_completion", return_value=True
                ) as mock_revert,
            ):
                with self.assertRaises(GitTreeDirtyError):
                    orchestrator.dispatch_tier2_execution(
                        "demo", 1, 1, auto_recover=True, cwd=root
                    )

            self.assertEqual(mock_verify.call_count, 1)
            mock_revert.assert_called_once_with(track_dir, 1, 1, cwd=root)
            self.assertIn("Initial failure", stderr_buf.getvalue())

    def test_repair_subprocess_crash_propagates_without_reverting_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synthetic_track(root, "demo", plan_md=self._COMPLETED_PLAN_MD)

            with (
                contextlib.redirect_stderr(io.StringIO()),
                patch.object(orchestrator, "verify_git_commit", return_value="base001"),
                patch.object(orchestrator, "generate_turn_prompt", return_value="EXEC PROMPT"),
                patch.object(orchestrator, "run_agy_turn", return_value=(0, "ok", "")),
                patch.object(
                    orchestrator, "check_working_tree_cleanliness", return_value=(True, ())
                ),
                patch.object(
                    orchestrator,
                    "verify_task_execution",
                    side_effect=SupervisorInvariantError("Initial failure"),
                ),
                patch.object(
                    orchestrator,
                    "dispatch_verification_repair_turn",
                    side_effect=ProcessExecutionError("repair agy crashed"),
                ),
                patch.object(orchestrator, "revert_false_task_completion") as mock_revert,
            ):
                with self.assertRaises(ProcessExecutionError):
                    orchestrator.dispatch_tier2_execution(
                        "demo", 1, 1, auto_recover=True, cwd=root
                    )

            mock_revert.assert_not_called()

    def test_persistent_supervisor_error_reverts_real_git_repo_and_never_loops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_md = (
                "# Demo Track Plan\n\n"
                "## Phase 1: Core Feature\n"
                "- [x] Task: Write failing unit tests for widget (TDD Red phase) [commit: deadbeef]\n"
                "- [ ] Task: Conductor - User Manual Verification 'Phase 1: Core Feature' (Protocol in workflow.md)\n"
            )
            track_dir = _create_synthetic_track(root, "demo", plan_md=plan_md)
            _init_git_repo(root, commit_msg="conductor(plan): mark Phase 1 Task 1 complete")

            with (
                contextlib.redirect_stderr(io.StringIO()),
                patch.object(orchestrator, "generate_turn_prompt", return_value="EXEC PROMPT"),
                patch.object(orchestrator, "run_agy_turn", return_value=(0, "ok", "")),
                patch.object(
                    orchestrator,
                    "verify_task_execution",
                    side_effect=SupervisorInvariantError("Persistent verification failure"),
                ),
                patch.object(
                    orchestrator, "dispatch_verification_repair_turn", return_value=True
                ) as mock_repair,
            ):
                with self.assertRaises(SupervisorInvariantError):
                    orchestrator.dispatch_tier2_execution(
                        "demo", 1, 1, auto_recover=True, cwd=root
                    )

            # Bounded to at most 1 repair attempt
            self.assertEqual(mock_repair.call_count, 1)

            # Real plan.md reverted on disk
            updated_plan = (track_dir / "plan.md").read_text(encoding="utf-8")
            self.assertIn(
                "- [ ] Task: Write failing unit tests for widget (TDD Red phase)",
                updated_plan,
            )
            self.assertNotIn("[commit: deadbeef]", updated_plan)

            # Real rollback commit created and tree left completely clean
            log_res = subprocess.run(
                ["git", "log", "-1", "--format=%s"],
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                log_res.stdout.strip(),
                "conductor(plan): revert unverified completion of Phase 1 Task 1",
            )
            status_res = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(status_res.stdout.strip(), "")

    def test_tier2_audit_aggregates_verification_and_commit_audit_failures_for_repair_turn(
        self,
    ) -> None:
        with self.subTest(case="direct_helper_aggregation"), tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo", plan_md=self._COMPLETED_PLAN_MD)

            with (
                patch.object(
                    orchestrator,
                    "verify_task_execution",
                    side_effect=SupervisorInvariantError(
                        "Red task modified production code: src/widget.py"
                    ),
                ),
                patch.object(
                    orchestrator,
                    "audit_git_commit_and_notes",
                    side_effect=SupervisorInvariantError(
                        "Missing git notes on commit 'abc1234'"
                    ),
                ) as mock_audit,
            ):
                with self.assertRaises(SupervisorInvariantError) as ctx:
                    orchestrator._run_tier2_verification_and_audit(
                        "demo", track_dir, 1, 1, "base001", root, RepoProfile()
                    )

            mock_audit.assert_called_once()
            self.assertIn(
                "Red task modified production code: src/widget.py", str(ctx.exception)
            )
            self.assertIn("Missing git notes on commit 'abc1234'", str(ctx.exception))

        with (
            self.subTest(case="dispatch_forwards_aggregated_error_to_repair_turn"),
            tempfile.TemporaryDirectory() as tmp,
        ):
            root = Path(tmp)
            _create_synthetic_track(root, "demo", plan_md=self._COMPLETED_PLAN_MD)

            with (
                contextlib.redirect_stderr(io.StringIO()),
                patch.object(orchestrator, "verify_git_commit", return_value="base001"),
                patch.object(orchestrator, "generate_turn_prompt", return_value="EXEC PROMPT"),
                patch.object(orchestrator, "run_agy_turn", return_value=(0, "ok", "")),
                patch.object(
                    orchestrator, "check_working_tree_cleanliness", return_value=(True, ())
                ),
                patch.object(
                    orchestrator,
                    "verify_task_execution",
                    side_effect=[
                        SupervisorInvariantError("Green test failed: widget assertion"),
                        True,
                    ],
                ),
                patch.object(
                    orchestrator,
                    "audit_git_commit_and_notes",
                    side_effect=[
                        SupervisorInvariantError(
                            "Latest commit on 'plan.md' (task 1) is missing 'conductor(plan)' prefix"
                        ),
                        True,
                    ],
                ),
                patch.object(
                    orchestrator,
                    "dispatch_verification_repair_turn",
                    return_value=True,
                ) as mock_repair,
                patch.object(orchestrator, "revert_false_task_completion"),
            ):
                try:
                    result = orchestrator.dispatch_tier2_execution(
                        "demo", 1, 1, auto_recover=True, cwd=root
                    )
                except SupervisorInvariantError as exc:
                    self.fail(
                        "Expected attempt 1 to aggregate verification and audit failures "
                        f"before the repair turn, but attempt 2 raised: {exc}"
                    )

            self.assertTrue(result)
            mock_repair.assert_called_once()
            repair_error = mock_repair.call_args.kwargs["error_message"]
            self.assertIn("Green test failed: widget assertion", repair_error)
            self.assertIn("missing 'conductor(plan)' prefix", repair_error)

        with self.subTest(case="single_violation_exact_messages"), tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo", plan_md=self._COMPLETED_PLAN_MD)

            with (
                patch.object(
                    orchestrator,
                    "verify_task_execution",
                    side_effect=SupervisorInvariantError("Single verification failure"),
                ),
                patch.object(orchestrator, "audit_git_commit_and_notes", return_value=True),
            ):
                with self.assertRaises(SupervisorInvariantError) as ctx:
                    orchestrator._run_tier2_verification_and_audit(
                        "demo", track_dir, 1, 1, "base001", root, RepoProfile()
                    )
            self.assertEqual(str(ctx.exception), "Single verification failure")

            with (
                patch.object(orchestrator, "verify_task_execution", return_value=True),
                patch.object(
                    orchestrator,
                    "audit_git_commit_and_notes",
                    side_effect=SupervisorInvariantError("Single audit failure"),
                ),
            ):
                with self.assertRaises(SupervisorInvariantError) as ctx:
                    orchestrator._run_tier2_verification_and_audit(
                        "demo", track_dir, 1, 1, "base001", root, RepoProfile()
                    )
            self.assertEqual(str(ctx.exception), "Single audit failure")

            unmarked_plan = (
                "# Demo Track Plan\n\n"
                "## Phase 1: Core Feature\n"
                "- [ ] Task: Write failing unit tests for widget (TDD Red phase)\n"
            )
            (track_dir / "plan.md").write_text(unmarked_plan, encoding="utf-8")
            with patch.object(orchestrator, "verify_task_execution", return_value=True):
                with self.assertRaises(SupervisorInvariantError) as ctx:
                    orchestrator._run_tier2_verification_and_audit(
                        "demo", track_dir, 1, 1, "base001", root, RepoProfile()
                    )
            self.assertEqual(
                str(ctx.exception),
                f"Task 1 in {track_dir / 'plan.md'} was not marked [x] with [commit: <sha>].",
            )

    def test_tier2_audit_combines_verification_failure_with_unmarked_plan_and_skips_commit_checks(
        self,
    ) -> None:
        cases = [
            (
                "unmarked",
                "# Demo Track Plan\n\n## Phase 1: Core Feature\n"
                "- [ ] Task: Write failing unit tests for widget (TDD Red phase)\n",
            ),
            (
                "missing_sha",
                "# Demo Track Plan\n\n## Phase 1: Core Feature\n"
                "- [x] Task: Write failing unit tests for widget (TDD Red phase)\n",
            ),
        ]
        for label, plan_md in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                track_dir = _create_synthetic_track(root, "demo", plan_md=plan_md)

                with (
                    patch.object(
                        orchestrator,
                        "verify_task_execution",
                        side_effect=SupervisorInvariantError(
                            "Red task test unexpectedly passed (exit code 0): pytest"
                        ),
                    ),
                    patch.object(orchestrator, "audit_git_commit_and_notes") as mock_audit,
                    patch.object(git_scope, "_assert_plan_commit") as mock_assert_plan_commit,
                ):
                    with self.assertRaises(SupervisorInvariantError) as ctx:
                        orchestrator._run_tier2_verification_and_audit(
                            "demo", track_dir, 1, 1, "base001", root, RepoProfile()
                        )

                err_msg = str(ctx.exception)
                self.assertIn(
                    "Red task test unexpectedly passed (exit code 0): pytest",
                    err_msg,
                )
                self.assertIn(
                    f"Task 1 in {track_dir / 'plan.md'} was not marked [x] with [commit: <sha>].",
                    err_msg,
                )
                mock_audit.assert_not_called()
                mock_assert_plan_commit.assert_not_called()

    def test_tier2_audit_propagates_process_execution_error_immediately(self) -> None:
        with self.subTest(case="verify_raises_process_error"), tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo", plan_md=self._COMPLETED_PLAN_MD)

            with (
                patch.object(
                    orchestrator,
                    "verify_task_execution",
                    side_effect=ProcessExecutionError("git diff failed"),
                ),
                patch.object(orchestrator, "parse_track_plan") as mock_parse,
                patch.object(orchestrator, "audit_git_commit_and_notes") as mock_audit,
            ):
                with self.assertRaises(ConductorError) as ctx:
                    orchestrator._run_tier2_verification_and_audit(
                        "demo", track_dir, 1, 1, "base001", root, RepoProfile()
                    )

            self.assertIsInstance(ctx.exception, ProcessExecutionError)
            mock_parse.assert_not_called()
            mock_audit.assert_not_called()

        with (
            self.subTest(case="audit_raises_process_error_after_verify_invariant_error"),
            tempfile.TemporaryDirectory() as tmp,
        ):
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo", plan_md=self._COMPLETED_PLAN_MD)

            with (
                patch.object(
                    orchestrator,
                    "verify_task_execution",
                    side_effect=SupervisorInvariantError("Verification mismatch"),
                ),
                patch.object(
                    orchestrator,
                    "audit_git_commit_and_notes",
                    side_effect=ProcessExecutionError("git log failed"),
                ),
            ):
                with self.assertRaises(ConductorError) as ctx:
                    orchestrator._run_tier2_verification_and_audit(
                        "demo", track_dir, 1, 1, "base001", root, RepoProfile()
                    )

            self.assertIsInstance(ctx.exception, ProcessExecutionError)

        for label, verify_exc, audit_exc in (
            ("verify_process_error", ProcessExecutionError("subprocess failure"), True),
            (
                "audit_process_error_after_verify_invariant",
                SupervisorInvariantError("Verification mismatch"),
                ProcessExecutionError("subprocess failure"),
            ),
        ):
            with (
                self.subTest(case=f"dispatch_no_repair_or_revert_{label}"),
                tempfile.TemporaryDirectory() as tmp,
            ):
                root = Path(tmp)
                _create_synthetic_track(root, "demo", plan_md=self._COMPLETED_PLAN_MD)

                with (
                    contextlib.redirect_stderr(io.StringIO()),
                    patch.object(orchestrator, "verify_git_commit", return_value="base001"),
                    patch.object(orchestrator, "generate_turn_prompt", return_value="EXEC PROMPT"),
                    patch.object(orchestrator, "run_agy_turn", return_value=(0, "ok", "")),
                    patch.object(
                        orchestrator, "check_working_tree_cleanliness", return_value=(True, ())
                    ),
                    patch.object(
                        orchestrator,
                        "verify_task_execution",
                        side_effect=verify_exc,
                    ),
                    patch.object(
                        orchestrator,
                        "audit_git_commit_and_notes",
                        side_effect=audit_exc if isinstance(audit_exc, Exception) else None,
                        return_value=True,
                    ),
                    patch.object(orchestrator, "dispatch_verification_repair_turn") as mock_repair,
                    patch.object(orchestrator, "revert_false_task_completion") as mock_revert,
                ):
                    with self.assertRaises(ConductorError) as ctx:
                        orchestrator.dispatch_tier2_execution(
                            "demo", 1, 1, auto_recover=True, cwd=root
                        )

                self.assertIsInstance(ctx.exception, ProcessExecutionError)
                mock_repair.assert_not_called()
                mock_revert.assert_not_called()


class TestGate1CheckpointDispatch(unittest.TestCase):
    """Verify Gate 1 checkpoint prompt generation, model defaults, cleanliness, and verification."""

    def test_happy_path_default_and_explicit_model(self) -> None:
        for explicit_model, expected_model in (
            (None, process.DEFAULT_CHECKPOINT_MODEL),
            ("custom-ckpt-model", "custom-ckpt-model"),
        ):
            with self.subTest(model=explicit_model), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                track_dir = _create_synthetic_track(root, "demo")
                prof = RepoProfile()
                stream_cfg = TurnStreamConfig(stream=True)

                with (
                    patch.object(orchestrator, "verify_git_commit", return_value="base999"),
                    patch.object(
                        orchestrator, "generate_turn_prompt", return_value="CHECKPOINT PROMPT"
                    ) as mock_gen,
                    patch.object(
                        orchestrator, "run_agy_turn", return_value=(0, "ok", "")
                    ) as mock_run,
                    patch.object(
                        orchestrator, "check_working_tree_cleanliness", return_value=(True, ())
                    ) as mock_clean,
                    patch.object(
                        orchestrator,
                        "verify_checkpoint_commit_and_notes",
                        return_value="c0ffee1",
                    ) as mock_verify,
                ):
                    sha = orchestrator.dispatch_gate1_checkpoint(
                        "demo",
                        1,
                        checkpoint_model=explicit_model,
                        timeout=333.0,
                        cwd=root,
                        stream_config=stream_cfg,
                        profile=prof,
                    )

                self.assertEqual(sha, "c0ffee1")
                mock_gen.assert_called_once_with(
                    "demo",
                    1,
                    task_num=None,
                    mode=PromptMode.CHECKPOINT,
                    unattended=True,
                    cwd=root,
                    profile=prof,
                )
                run_kwargs = mock_run.call_args.kwargs
                self.assertEqual(run_kwargs["mode"], "auto")
                self.assertEqual(run_kwargs["model"], expected_model)
                self.assertEqual(run_kwargs["timeout"], 333.0)
                self.assertEqual(run_kwargs["cwd"], root)
                self.assertEqual(run_kwargs["stream_config"], stream_cfg)
                self.assertTrue(
                    str(run_kwargs["log_file"])
                    .replace("\\", "/")
                    .endswith("logs/phase-1-checkpoint.log")
                )
                mock_clean.assert_called_once_with(root, path_rules=prof.paths)
                mock_verify.assert_called_once_with(
                    phase_num=1,
                    plan_path=track_dir / "plan.md",
                    cwd=root,
                    base_sha="base999",
                )

    def test_gate1_failure_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synthetic_track(root, "demo")

            # Non-zero exit
            with (
                patch.object(orchestrator, "verify_git_commit", return_value="base999"),
                patch.object(orchestrator, "generate_turn_prompt", return_value="CHECKPOINT PROMPT"),
                patch.object(orchestrator, "run_agy_turn", return_value=(2, "", "ckpt err")),
                patch.object(orchestrator, "check_working_tree_cleanliness") as mock_clean,
                patch.object(orchestrator, "verify_checkpoint_commit_and_notes") as mock_verify,
            ):
                with self.assertRaises(ProcessExecutionError):
                    orchestrator.dispatch_gate1_checkpoint("demo", 1, cwd=root)
                mock_clean.assert_not_called()
                mock_verify.assert_not_called()

            # Dirty tree
            with (
                patch.object(orchestrator, "verify_git_commit", return_value="base999"),
                patch.object(orchestrator, "generate_turn_prompt", return_value="CHECKPOINT PROMPT"),
                patch.object(orchestrator, "run_agy_turn", return_value=(0, "ok", "")),
                patch.object(
                    orchestrator,
                    "check_working_tree_cleanliness",
                    return_value=(False, ("uncommitted.txt",)),
                ),
                patch.object(orchestrator, "verify_checkpoint_commit_and_notes") as mock_verify,
            ):
                with self.assertRaises(GitTreeDirtyError):
                    orchestrator.dispatch_gate1_checkpoint("demo", 1, cwd=root)
                mock_verify.assert_not_called()

            # Checkpoint audit failure
            with (
                patch.object(orchestrator, "verify_git_commit", return_value="base999"),
                patch.object(orchestrator, "generate_turn_prompt", return_value="CHECKPOINT PROMPT"),
                patch.object(orchestrator, "run_agy_turn", return_value=(0, "ok", "")),
                patch.object(
                    orchestrator, "check_working_tree_cleanliness", return_value=(True, ())
                ),
                patch.object(
                    orchestrator,
                    "verify_checkpoint_commit_and_notes",
                    side_effect=SupervisorInvariantError("missing checkpoint note"),
                ),
            ):
                with self.assertRaises(SupervisorInvariantError):
                    orchestrator.dispatch_gate1_checkpoint("demo", 1, cwd=root)


class TestGate2ReviewDispatch(unittest.TestCase):
    """Verify Gate 2 review dispatch, report/stdout resolution, conversation capture, and severity."""

    def test_happy_path_report_file_and_brain_dir_capture(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo")
            brain_dir = root / "brain"
            brain_dir.mkdir()
            (brain_dir / "uuid-old").mkdir()
            stream_cfg = TurnStreamConfig(stream=True)
            report_path = track_dir / "phase-1-review.md"

            def fake_run(*args: object, **kwargs: object) -> tuple[int, str, str]:
                report_path.write_text(
                    "# Phase 1 Review\n\n### High: Fix race condition\n", encoding="utf-8"
                )
                (brain_dir / "uuid-new").mkdir()
                return (0, "done", "")

            with (
                patch.object(
                    orchestrator, "generate_turn_prompt", wraps=templates.generate_turn_prompt
                ) as mock_gen,
                patch.object(orchestrator, "run_agy_turn", side_effect=fake_run) as mock_run,
            ):
                result = orchestrator.dispatch_gate2_review(
                    "demo",
                    1,
                    review_model="custom-review-model",
                    timeout=500.0,
                    cwd=root,
                    brain_dir=brain_dir,
                    stream_config=stream_cfg,
                )

            mock_gen.assert_called_once()
            self.assertEqual(mock_gen.call_args.kwargs["mode"], PromptMode.REVIEW)
            self.assertEqual(mock_gen.call_args.kwargs["report_path"], report_path)

            run_kwargs = mock_run.call_args.kwargs
            self.assertEqual(run_kwargs["mode"], "auto")
            self.assertEqual(run_kwargs["model"], "custom-review-model")
            self.assertEqual(run_kwargs["stream_config"], stream_cfg)
            self.assertTrue(
                str(run_kwargs["log_file"])
                .replace("\\", "/")
                .endswith("logs/phase-1-review.log")
            )

            self.assertEqual(
                result,
                ReviewResult(
                    report_path=report_path,
                    conversation_id="uuid-new",
                    has_critical_or_high=True,
                    findings=("### High: Fix race condition",),
                    exit_code=2,
                ),
            )

    def test_ndjson_log_conversation_id_takes_precedence_over_brain_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo")
            brain_dir = root / "brain"
            brain_dir.mkdir()
            report_path = track_dir / "phase-1-review.md"

            def fake_run(*args: object, **kwargs: object) -> tuple[int, str, str]:
                log_path = Path(kwargs["log_file"])
                log_path.parent.mkdir(parents=True, exist_ok=True)
                log_path.write_text(
                    json.dumps({"event": "init", "conversation_id": "conv-exact-log-id"}) + "\n",
                    encoding="utf-8",
                )
                (brain_dir / "uuid-concurrent-subagent").mkdir()
                report_path.write_text("## Review\n### Medium: Minor cleanup\n", encoding="utf-8")
                return (0, "ok", "")

            with patch.object(orchestrator, "run_agy_turn", side_effect=fake_run):
                result = orchestrator.dispatch_gate2_review(
                    "demo", 1, cwd=root, brain_dir=brain_dir
                )

            self.assertEqual(result.conversation_id, "conv-exact-log-id")
            self.assertFalse(result.has_critical_or_high)
            self.assertEqual(result.exit_code, 0)

    def test_stdout_fallback_persists_report_when_file_not_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo")
            brain_dir = root / "brain"
            brain_dir.mkdir()
            report_path = track_dir / "phase-1-review.md"
            stdout_body = "## Review\n### Medium: Polish docs\n"

            with patch.object(
                orchestrator, "run_agy_turn", return_value=(0, stdout_body, "")
            ):
                result = orchestrator.dispatch_gate2_review(
                    "demo", 1, cwd=root, brain_dir=brain_dir
                )

            self.assertTrue(report_path.is_file())
            self.assertEqual(report_path.read_text(encoding="utf-8"), stdout_body)
            self.assertEqual(result.report_path, report_path)
            self.assertFalse(result.has_critical_or_high)
            self.assertEqual(result.findings, ())
            self.assertEqual(result.exit_code, 0)

    def test_stale_report_ignored_and_overwritten_with_fresh_stdout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo")
            brain_dir = root / "brain"
            brain_dir.mkdir()
            report_path = track_dir / "phase-1-review.md"
            report_path.write_text("### [Critical] Stale issue\n", encoding="utf-8")
            old_ns = 1_600_000_000_000_000_000
            os.utime(report_path, ns=(old_ns, old_ns))

            fresh_stdout = "## Review\n### Medium: Clean pass\n"
            with patch.object(
                orchestrator, "run_agy_turn", return_value=(0, fresh_stdout, "")
            ):
                result = orchestrator.dispatch_gate2_review(
                    "demo", 1, cwd=root, brain_dir=brain_dir
                )

            self.assertEqual(report_path.read_text(encoding="utf-8"), fresh_stdout)
            self.assertFalse(result.has_critical_or_high)
            self.assertEqual(result.findings, ())
            self.assertEqual(result.exit_code, 0)

    def test_custom_review_severity_pattern_and_brain_dir_env_var(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo")
            env_brain = root / "env-brain"
            env_brain.mkdir()
            report_path = track_dir / "phase-1-review.md"
            custom_profile = RepoProfile(
                supervisor=SupervisorProfile(review_severity_pattern=r"^###\s+BLOCKER:")
            )

            def fake_run(*args: object, **kwargs: object) -> tuple[int, str, str]:
                report_path.write_text("### BLOCKER: Missing check\n", encoding="utf-8")
                (env_brain / "conv-from-env").mkdir()
                return (0, "ok", "")

            with (
                patch.dict(os.environ, {streaming.BRAIN_DIR_ENV_VAR: str(env_brain)}),
                patch.object(orchestrator, "run_agy_turn", side_effect=fake_run),
            ):
                result = orchestrator.dispatch_gate2_review(
                    "demo", 1, cwd=root, brain_dir=None, profile=custom_profile
                )

            self.assertEqual(result.conversation_id, "conv-from-env")
            self.assertTrue(result.has_critical_or_high)
            self.assertEqual(result.findings, ("### BLOCKER: Missing check",))
            self.assertEqual(result.exit_code, 2)

    def test_rerun_review_ignores_stale_log_conversation_id_and_uses_profile_brain_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track_dir = _create_synthetic_track(root, "demo")
            profile_brain = root / "profile-brain"
            profile_brain.mkdir()
            log_path = track_dir / "logs" / "phase-1-review.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(
                json.dumps({"event": "init", "conversation_id": "conv-stale-run-1"}) + "\n",
                encoding="utf-8",
            )
            report_path = track_dir / "phase-1-review.md"
            custom_profile = RepoProfile(
                models=ModelsProfile(default_brain_dir=str(profile_brain))
            )

            # Case 1: Re-run appends a fresh NDJSON init event -> returns run 2 ID, not stale run 1
            def fake_run_appends_ndjson(*args: object, **kwargs: object) -> tuple[int, str, str]:
                with open(kwargs["log_file"], "a", encoding="utf-8") as fh:
                    fh.write(
                        json.dumps({"event": "init", "conversation_id": "conv-fresh-run-2"}) + "\n"
                    )
                report_path.write_text("## Review\n### Medium: OK\n", encoding="utf-8")
                return (0, "ok", "")

            with (
                patch.dict(os.environ, {streaming.BRAIN_DIR_ENV_VAR: ""}, clear=False),
                patch.object(orchestrator, "run_agy_turn", side_effect=fake_run_appends_ndjson),
            ):
                res1 = orchestrator.dispatch_gate2_review(
                    "demo", 1, cwd=root, brain_dir=None, profile=custom_profile
                )
            self.assertEqual(res1.conversation_id, "conv-fresh-run-2")

            # Case 2: Re-run writes plain buffered output (no new NDJSON) -> falls back to profile default_brain_dir
            def fake_run_plain_append(*args: object, **kwargs: object) -> tuple[int, str, str]:
                with open(kwargs["log_file"], "a", encoding="utf-8") as fh:
                    fh.write("=== AGY TURN ===\nplain output\n")
                (profile_brain / "conv-from-profile-brain").mkdir()
                return (0, "## Review\n### Low: Nit\n", "")

            with (
                patch.dict(os.environ, {streaming.BRAIN_DIR_ENV_VAR: ""}, clear=False),
                patch.object(orchestrator, "run_agy_turn", side_effect=fake_run_plain_append),
            ):
                res2 = orchestrator.dispatch_gate2_review(
                    "demo", 1, cwd=root, brain_dir=None, profile=custom_profile
                )
            self.assertEqual(res2.conversation_id, "conv-from-profile-brain")

    def test_gate2_failure_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_synthetic_track(root, "demo")
            brain_dir = root / "brain"
            brain_dir.mkdir()

            # Non-zero exit
            with patch.object(
                orchestrator, "run_agy_turn", return_value=(5, "", "review crash")
            ):
                with self.assertRaises(ProcessExecutionError):
                    orchestrator.dispatch_gate2_review("demo", 1, cwd=root, brain_dir=brain_dir)

            # Exit 0 but no fresh report and whitespace-only stdout
            with patch.object(
                orchestrator, "run_agy_turn", return_value=(0, "   \n\t  ", "")
            ):
                with self.assertRaises(ProcessExecutionError):
                    orchestrator.dispatch_gate2_review("demo", 1, cwd=root, brain_dir=brain_dir)


if __name__ == "__main__":
    unittest.main()
