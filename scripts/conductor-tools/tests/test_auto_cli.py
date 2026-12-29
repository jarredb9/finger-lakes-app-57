"""Unit tests for `conductor_tools.auto_cli` CLI parser, routing, and lifecycle invariants."""

from __future__ import annotations

import contextlib
import importlib
import io
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from conductor_tools import (
    git_scope,
    models,
    orchestrator,
    parser as parser_mod,
    process,
    profile as profile_mod,
    streaming,
    supervisor,
)
import conductor_tools.auto_cli as auto_cli
from conductor_tools.models import (
    ProcessExecutionError,
    ReviewResult,
    SupervisorInvariantError,
    TurnStreamConfig,
)
from conductor_tools.profile import RepoProfile
from conductor_tools.streaming import DualLogger

_TIMESTAMPED_ERROR_RE = re.compile(r"^\[conductor-auto\] \[\d{2}:\d{2}:\d{2}\] ERROR:", re.MULTILINE)
_CLEAN_ENV_OVERRIDES = {
    "CONDUCTOR_MODEL_FAMILY": "",
    "CONDUCTOR_PLAN_MODEL": "",
    "CONDUCTOR_EXEC_MODEL": "",
    "CONDUCTOR_REPAIR_MODEL": "",
    "CONDUCTOR_CHECKPOINT_MODEL": "",
    "CONDUCTOR_REVIEW_MODEL": "",
    "CONDUCTOR_BRAIN_DIR": "",
}


def _write_synthetic_repo(
    root: Path,
    *,
    tracks: dict[str, str] | None = None,
    tracks_md: str | None = None,
    profile_toml: str | None = None,
    with_git_dir: bool = False,
) -> Path:
    """Create a synthetic repository with `conductor/` tracks and optional `profile.toml`/`.git`."""
    conductor_dir = root / "conductor"
    tracks_dir = conductor_dir / "tracks"
    tracks_dir.mkdir(parents=True, exist_ok=True)

    if tracks is None:
        tracks = {
            "alpha-track_20261117": (
                "# Implementation Plan: Alpha Track\n\n"
                "## Phase 1: Core Module\n"
                "- [ ] Task: Write failing unit tests for widget (Red phase)\n"
                "    - [ ] Add assertions in `tests/test_widget.py`\n"
                "- [ ] Task: Implement widget module (Green phase)\n"
                "    - [ ] Create `src/widget.py`\n"
                "- [ ] Task: Conductor - User Manual Verification 'Phase 1: Core Module' (Protocol in workflow.md)\n\n"
                "## Phase 2: Follow-up Module\n"
                "- [ ] Task: Add helper module (Red phase)\n"
                "- [ ] Task: Conductor - User Manual Verification 'Phase 2: Follow-up Module' (Protocol in workflow.md)\n"
            )
        }

    for track_name, plan_text in tracks.items():
        t_dir = tracks_dir / track_name
        t_dir.mkdir(parents=True, exist_ok=True)
        (t_dir / "plan.md").write_text(plan_text, encoding="utf-8")
        (t_dir / "spec.md").write_text("# Synthetic Spec\n\nGeneric repository spec.\n", encoding="utf-8")

    if tracks_md is None:
        rows = []
        for idx, track_name in enumerate(tracks):
            marker = "[~]" if idx == 0 else "[ ]"
            rows.append(f"| **{track_name}** | Synthetic track | {marker} |")
        tracks_md = (
            "# Tracks Registry\n\n"
            "| Track | Description | Status |\n"
            "| :--- | :--- | :--- |\n"
            + "\n".join(rows)
            + "\n"
        )
    (conductor_dir / "tracks.md").write_text(tracks_md, encoding="utf-8")

    if profile_toml is not None:
        (conductor_dir / "profile.toml").write_text(profile_toml, encoding="utf-8")

    if with_git_dir:
        (root / ".git").mkdir(parents=True, exist_ok=True)

    return root


def _run_main(argv: list[str]) -> tuple[int, str, str]:
    """Invoke `auto_cli.main(argv)` and return `(exit_code, stdout, stderr)`."""
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        rc = auto_cli.main(argv)
    return rc, out_buf.getvalue(), err_buf.getvalue()


def _clean_review(track_dir: Path, phase_num: int, conv_id: str = "conv-100") -> ReviewResult:
    """Build a clean `ReviewResult` for `phase_num`."""
    return ReviewResult(
        report_path=track_dir / f"phase-{phase_num}-review.md",
        conversation_id=conv_id,
        has_critical_or_high=False,
        findings=(),
        exit_code=0,
    )


class TestAutoCliModuleContract(unittest.TestCase):
    """Verify public exports, collaborator identity, and zero Finger Lakes coupling."""

    def test_exports_and_collaborator_identity(self) -> None:
        for name in ("build_parser", "parse_args", "main"):
            self.assertIn(name, auto_cli.__all__)
            self.assertTrue(callable(getattr(auto_cli, name)))

        self.assertIs(auto_cli.ConductorError, models.ConductorError)
        self.assertIs(auto_cli.ReviewResult, models.ReviewResult)
        self.assertIs(auto_cli.TurnStreamConfig, models.TurnStreamConfig)
        self.assertIs(auto_cli.DualLogger, streaming.DualLogger)
        self.assertIs(auto_cli.resolve_brain_dir, streaming.resolve_brain_dir)
        self.assertIs(auto_cli.parse_timeout, process.parse_timeout)
        self.assertIs(auto_cli.resolve_model_config, process.resolve_model_config)
        self.assertIs(auto_cli.format_resume_command, process.format_resume_command)
        self.assertIs(auto_cli.load_repo_profile, profile_mod.load_repo_profile)
        self.assertIs(auto_cli.resolve_repo_root, git_scope.resolve_repo_root)
        self.assertIs(auto_cli.resolve_track_dir, git_scope.resolve_track_dir)
        self.assertIs(auto_cli.get_active_track, parser_mod.get_active_track)
        self.assertIs(auto_cli.parse_track_plan, parser_mod.parse_track_plan)
        self.assertIs(auto_cli.get_active_phase, parser_mod.get_active_phase)
        self.assertIs(auto_cli.get_pending_tasks, parser_mod.get_pending_tasks)
        self.assertIs(auto_cli.check_working_tree_cleanliness, supervisor.check_working_tree_cleanliness)
        self.assertIs(auto_cli.dispatch_tier1_planning, orchestrator.dispatch_tier1_planning)
        self.assertIs(auto_cli.dispatch_tier2_execution, orchestrator.dispatch_tier2_execution)
        self.assertIs(auto_cli.dispatch_gate1_checkpoint, orchestrator.dispatch_gate1_checkpoint)
        self.assertIs(auto_cli.dispatch_gate2_review, orchestrator.dispatch_gate2_review)
        self.assertIs(auto_cli.should_skip_tier1_plan, orchestrator.should_skip_tier1_plan)
        self.assertIs(auto_cli.should_skip_gate2_review, orchestrator.should_skip_gate2_review)
        self.assertIs(auto_cli.format_gate2_skip_reason, orchestrator.format_gate2_skip_reason)

    def test_zero_finger_lakes_hardcoding_or_importlib_during_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(Path(tmp) / "repo")
            with (
                patch.dict(os.environ, _CLEAN_ENV_OVERRIDES, clear=False),
                patch.object(subprocess, "run", side_effect=AssertionError("subprocess.run must not be called")),
                patch.object(subprocess, "Popen", side_effect=AssertionError("subprocess.Popen must not be called")),
                patch.object(
                    importlib,
                    "import_module",
                    side_effect=AssertionError("importlib.import_module must not be called"),
                ),
            ):
                rc, stdout, stderr = _run_main(["-C", str(root), "--dry-run"])

            self.assertEqual(rc, 0)
            combined = f"{stdout}\n{stderr}".lower()
            self.assertNotIn("finger-lakes", combined)
            self.assertNotIn("run-jest-container", combined)
            self.assertFalse((root / "conductor" / "tracks" / "alpha-track_20261117" / "logs" / "conductor-auto.log").exists())


class TestAutoCliParserAndFlags(unittest.TestCase):
    """Verify `build_parser()` / `parse_args()` defaults, flags, and rejected arguments."""

    def test_parse_args_defaults(self) -> None:
        args = auto_cli.parse_args([])
        for attr in (
            "track",
            "repo_root",
            "phase",
            "task",
            "timeout",
            "heartbeat",
            "brain_dir",
            "model_family",
            "plan_model",
            "exec_model",
            "repair_model",
            "checkpoint_model",
            "review_model",
        ):
            self.assertIsNone(getattr(args, attr), msg=f"Expected {attr} default to be None")

        for attr in (
            "force_plan",
            "skip_plan",
            "no_review",
            "force_review",
            "review_only",
            "auto_recover",
            "dry_run",
        ):
            self.assertFalse(getattr(args, attr), msg=f"Expected {attr} default to be False")

    def test_parse_args_accepts_all_long_and_short_flags(self) -> None:
        args = auto_cli.parse_args(
            [
                "-C",
                "/tmp/repo",
                "my-track",
                "--phase",
                "3",
                "--task",
                "2",
                "--force-plan",
                "--skip-plan",
                "--timeout",
                "20m",
                "--heartbeat",
                "10s",
                "--brain-dir",
                "/tmp/brain",
                "--model-family",
                "custom-fam",
                "--plan-model",
                "pm",
                "--exec-model",
                "em",
                "--repair-model",
                "rpm",
                "--checkpoint-model",
                "cm",
                "--review-model",
                "rm",
                "--no-review",
                "--force-review",
                "--review-only",
                "--auto-recover",
                "--dry-run",
            ]
        )
        self.assertEqual(args.repo_root, "/tmp/repo")
        self.assertEqual(args.track, "my-track")
        self.assertEqual(args.phase, 3)
        self.assertEqual(args.task, 2)
        self.assertTrue(args.force_plan)
        self.assertTrue(args.skip_plan)
        self.assertEqual(args.timeout, "20m")
        self.assertEqual(args.heartbeat, "10s")
        self.assertEqual(args.brain_dir, "/tmp/brain")
        self.assertEqual(args.model_family, "custom-fam")
        self.assertEqual(args.plan_model, "pm")
        self.assertEqual(args.exec_model, "em")
        self.assertEqual(args.repair_model, "rpm")
        self.assertEqual(args.checkpoint_model, "cm")
        self.assertEqual(args.review_model, "rm")
        self.assertTrue(args.no_review)
        self.assertTrue(args.force_review)
        self.assertTrue(args.review_only)
        self.assertTrue(args.auto_recover)
        self.assertTrue(args.dry_run)

        alias_args = auto_cli.parse_args(["--repo-root", "/tmp/repo2"])
        self.assertEqual(alias_args.repo_root, "/tmp/repo2")

    def test_parse_args_rejects_unattended_and_removed_full_flags(self) -> None:
        for flag in ("--unattended", "--full"):
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                with self.assertRaises(SystemExit) as ctx:
                    auto_cli.parse_args([flag])
            self.assertEqual(ctx.exception.code, 2)
            self.assertIn(flag, err_buf.getvalue())

        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            with self.assertRaises(SystemExit) as ctx:
                auto_cli.main(["--unattended"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("--unattended", err_buf.getvalue())

    def test_parse_args_accepts_heartbeat_zero_and_numeric_timeout(self) -> None:
        args = auto_cli.parse_args(["--heartbeat", "0", "--timeout", "120"])
        self.assertEqual(args.heartbeat, "0")
        self.assertEqual(args.timeout, "120")
        self.assertEqual(auto_cli.parse_timeout(args.heartbeat), 0.0)
        self.assertEqual(auto_cli.parse_timeout(args.timeout), 120.0)


class TestRepoRootProfileAndStartupValidation(unittest.TestCase):
    """Verify repo root discovery, profile loading, and startup flag validation."""

    def test_repo_root_flag_resolves_synthetic_repo_without_profile_toml_from_unrelated_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(Path(tmp) / "synthetic-repo")
            unrelated = Path(tmp) / "unrelated-cwd"
            unrelated.mkdir()
            orig_cwd = os.getcwd()
            try:
                os.chdir(unrelated)
                with patch.dict(os.environ, _CLEAN_ENV_OVERRIDES, clear=False):
                    for flag in ("-C", "--repo-root"):
                        rc, stdout, stderr = _run_main([flag, str(root), "--dry-run"])
                        self.assertEqual(rc, 0, msg=stderr)
                        self.assertIn("alpha-track_20261117", stdout)
                        self.assertIn("gemini-helium", stdout)
                        self.assertIn("repair=gemini-helium-high", stdout)
                        self.assertIn("review=gemini-helium-xhigh", stdout)
                        self.assertIn("[DRY-RUN] Would dispatch Tier 1 planning", stdout)
                        self.assertIn("[DRY-RUN] Would dispatch Tier 2 execution", stdout)
                        self.assertIn("[DRY-RUN] Would dispatch Gate 1 checkpoint", stdout)
                        self.assertIn("[DRY-RUN] Would dispatch Gate 2 review", stdout)
            finally:
                os.chdir(orig_cwd)

    def test_cwd_git_boundary_and_invalid_repo_root_fast_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            plain_dir = tmp_path / "plain"
            plain_dir.mkdir()
            missing_dir = tmp_path / "does-not-exist"

            for bad_root in (str(missing_dir), str(plain_dir), ""):
                rc, _stdout, stderr = _run_main(["-C", bad_root, "--dry-run"])
                self.assertEqual(rc, 1)
                self.assertRegex(stderr, _TIMESTAMPED_ERROR_RE)

            outer_repo = _write_synthetic_repo(tmp_path / "outer-repo")
            nested_repo = outer_repo / "nested-git-repo"
            (nested_repo / ".git").mkdir(parents=True)
            nested_subdir = nested_repo / "pkg"
            nested_subdir.mkdir()

            orig_cwd = os.getcwd()
            try:
                os.chdir(nested_subdir)
                rc, _stdout, stderr = _run_main(["--dry-run"])
                self.assertEqual(rc, 1)
                self.assertRegex(stderr, _TIMESTAMPED_ERROR_RE)
            finally:
                os.chdir(orig_cwd)

    def test_invalid_profile_toml_fast_fails_with_timestamped_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(
                Path(tmp) / "repo",
                profile_toml="[bogus]\nfoo = 1\n",
            )
            rc, _stdout, stderr = _run_main(["-C", str(root), "--dry-run"])
            self.assertEqual(rc, 1)
            self.assertRegex(stderr, _TIMESTAMPED_ERROR_RE)

    def test_startup_flag_validation_errors_include_timestamps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(Path(tmp) / "repo")
            empty_root = _write_synthetic_repo(
                Path(tmp) / "empty-repo",
                tracks={},
                tracks_md="# Tracks Registry\n\n| Track | Description | Status |\n| :--- | :--- | :--- |\n",
            )

            cases: list[tuple[list[str], str]] = [
                (["-C", str(root), "--review-only", "--no-review"], "--review-only"),
                (["-C", str(root), "--timeout", "0s"], "Invalid --timeout value"),
                (["-C", str(root), "--timeout", "-10s"], "Invalid --timeout value"),
                (["-C", str(root), "--timeout", "bad"], "Invalid --timeout value"),
                (["-C", str(root), "--heartbeat=-5s"], "Invalid --heartbeat value"),
                (["-C", str(root), "--heartbeat", "bad"], "Invalid --heartbeat value"),
                (["-C", str(root), "--phase", "0"], "--phase"),
                (["-C", str(root), "--phase", "-1"], "--phase"),
                (["-C", str(root), "--task", "0"], "--task"),
                (["-C", str(root), "--task", "-2"], "--task"),
                (["-C", str(root), "missing-nonexistent-track"], "Track plan not found"),
                (["-C", str(empty_root)], "No active track found"),
            ]

            for argv, expected_substr in cases:
                with self.subTest(argv=argv):
                    rc, _stdout, stderr = _run_main(argv)
                    self.assertEqual(rc, 1)
                    self.assertRegex(stderr, _TIMESTAMPED_ERROR_RE)
                    self.assertIn(expected_substr, stderr)

    def test_direct_track_path_and_active_track_auto_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(Path(tmp) / "repo")
            track_dir = root / "conductor" / "tracks" / "alpha-track_20261117"

            rc_path, stdout_path, stderr_path = _run_main(
                ["-C", str(root), "conductor/tracks/alpha-track_20261117", "--dry-run"]
            )
            self.assertEqual(rc_path, 0, msg=stderr_path)
            self.assertIn("alpha-track_20261117", stdout_path)

            rc_auto, stdout_auto, stderr_auto = _run_main(["-C", str(root), "--dry-run"])
            self.assertEqual(rc_auto, 0, msg=stderr_auto)
            self.assertIn("alpha-track_20261117", stdout_auto)

            with (
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True) as mock_t1,
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True) as mock_t2,
                patch.object(auto_cli, "dispatch_gate1_checkpoint", return_value="abc1234") as mock_g1,
                patch.object(auto_cli, "dispatch_gate2_review", return_value=_clean_review(track_dir, 1)) as mock_g2,
            ):
                rc_live, _stdout_live, stderr_live = _run_main(
                    ["-C", str(root), "conductor/tracks/alpha-track_20261117", "--phase", "1", "--task", "1"]
                )
            self.assertEqual(rc_live, 0, msg=stderr_live)
            mock_t1.assert_called_once()
            self.assertEqual(mock_t1.call_args.kwargs["track_name"], "alpha-track_20261117")
            mock_t2.assert_called_once()
            self.assertEqual(mock_t2.call_args.kwargs["track_name"], "alpha-track_20261117")
            mock_g1.assert_not_called()
            mock_g2.assert_not_called()

    def test_direct_track_path_outside_tracks_dir_and_shadowed_archive_preserve_track_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(Path(tmp) / "repo")
            plan_text = (
                "# Implementation Plan: Custom Track\n\n"
                "## Phase 1: Custom Scope\n"
                "- [ ] Task: Implement feature (Green phase)\n"
                "- [ ] Task: Conductor - User Manual Verification 'Phase 1: Custom Scope' (Protocol in workflow.md)\n"
            )

            # 1. Direct path outside conductor/tracks and conductor/archive
            custom_track = root / "custom-tracks" / "ext-track"
            custom_track.mkdir(parents=True)
            (custom_track / "plan.md").write_text(plan_text, encoding="utf-8")
            (custom_track / "spec.md").write_text("# Custom Spec\n", encoding="utf-8")

            with (
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True) as mock_t1,
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True) as mock_t2,
            ):
                rc_ext, stdout_ext, stderr_ext = _run_main(
                    ["-C", str(root), "custom-tracks/ext-track", "--phase", "1", "--task", "1"]
                )
            self.assertEqual(rc_ext, 0, msg=stderr_ext)
            self.assertIn("ext-track", stdout_ext)
            self.assertEqual(mock_t1.call_args.kwargs["track_name"], str(custom_track.resolve()))
            self.assertEqual(mock_t2.call_args.kwargs["track_name"], str(custom_track.resolve()))

            # Verify downstream orchestrator/templates resolve that exact track_ref without crashing
            with (
                patch.object(orchestrator, "run_agy_turn", return_value=(0, "ok", "")) as mock_agy,
                patch.object(orchestrator, "assert_post_plan_invariants", return_value=None),
            ):
                self.assertTrue(
                    orchestrator.dispatch_tier1_planning(
                        mock_t1.call_args.kwargs["track_name"], 1, 1, cwd=root
                    )
                )
            mock_agy.assert_called_once()

            # 2. Archived track shadowed by an active track with the exact same basename
            shadowed_archive = root / "conductor" / "archive" / "alpha-track_20261117"
            shadowed_archive.mkdir(parents=True)
            (shadowed_archive / "plan.md").write_text(plan_text, encoding="utf-8")
            (shadowed_archive / "spec.md").write_text("# Archived Spec\n", encoding="utf-8")

            with patch.object(
                auto_cli,
                "dispatch_gate2_review",
                return_value=_clean_review(shadowed_archive, 1),
            ) as mock_g2:
                rc_arch, _stdout_arch, stderr_arch = _run_main(
                    ["-C", str(root), "conductor/archive/alpha-track_20261117", "--review-only", "--phase", "1"]
                )
            self.assertEqual(rc_arch, 0, msg=stderr_arch)
            self.assertEqual(mock_g2.call_args.kwargs["track_name"], str(shadowed_archive.resolve()))


class TestPreflightCleanlinessGate(unittest.TestCase):
    """Verify pre-flight git working-tree cleanliness checks."""

    def test_preflight_dirty_tree_fails_fast_unless_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(Path(tmp) / "repo", with_git_dir=True)
            with (
                patch.object(
                    auto_cli,
                    "check_working_tree_cleanliness",
                    return_value=(False, ("src/dirty.py",)),
                ) as mock_clean,
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True) as mock_t1,
            ):
                rc_live, _stdout, stderr = _run_main(["-C", str(root), "alpha-track_20261117"])
                self.assertEqual(rc_live, 1)
                mock_clean.assert_called_once()
                self.assertEqual(mock_clean.call_args.kwargs["cwd"], root.resolve())
                self.assertIn("path_rules", mock_clean.call_args.kwargs)
                mock_t1.assert_not_called()
                self.assertIn("src/dirty.py", stderr)

                rc_dry, _stdout_dry, stderr_dry = _run_main(["-C", str(root), "alpha-track_20261117", "--dry-run"])
                self.assertEqual(rc_dry, 0, msg=stderr_dry)
                mock_clean.assert_called_once()

    def test_preflight_cleanliness_conductor_error_returns_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(Path(tmp) / "repo", with_git_dir=True)
            with (
                patch.object(
                    auto_cli,
                    "check_working_tree_cleanliness",
                    side_effect=ProcessExecutionError("git status failed"),
                ),
                patch.object(auto_cli, "dispatch_tier1_planning") as mock_t1,
                patch.object(auto_cli, "dispatch_tier2_execution") as mock_t2,
            ):
                rc, _stdout, stderr = _run_main(["-C", str(root), "alpha-track_20261117"])

            self.assertEqual(rc, 1)
            self.assertIn("Pre-flight git cleanliness check failed", stderr)
            mock_t1.assert_not_called()
            mock_t2.assert_not_called()

    def test_preflight_skipped_when_repo_has_no_git_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(Path(tmp) / "repo", with_git_dir=False)
            track_dir = root / "conductor" / "tracks" / "alpha-track_20261117"
            with (
                patch.object(auto_cli, "check_working_tree_cleanliness") as mock_clean,
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True),
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True),
                patch.object(auto_cli, "dispatch_gate1_checkpoint", return_value="abc1234"),
                patch.object(auto_cli, "dispatch_gate2_review", return_value=_clean_review(track_dir, 1)),
            ):
                rc, _stdout, stderr = _run_main(["-C", str(root), "alpha-track_20261117"])

            self.assertEqual(rc, 0, msg=stderr)
            mock_clean.assert_not_called()


class TestCheckpointTaskErrorAndSingleTaskSelection(unittest.TestCase):
    """Verify `--task` targeting checkpoints, single regular tasks, and completed states."""

    def test_task_flag_targeting_pending_checkpoint_errors_cleanly_non_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(Path(tmp) / "repo")
            with (
                patch.object(auto_cli, "dispatch_tier1_planning") as mock_t1,
                patch.object(auto_cli, "dispatch_tier2_execution") as mock_t2,
                patch.object(auto_cli, "dispatch_gate1_checkpoint") as mock_g1,
                patch.object(auto_cli, "dispatch_gate2_review") as mock_g2,
            ):
                for extra in ([], ["--dry-run"]):
                    with self.subTest(extra=extra):
                        rc, _stdout, stderr = _run_main(
                            ["-C", str(root), "alpha-track_20261117", "--phase", "1", "--task", "3", *extra]
                        )
                        self.assertEqual(rc, 1)
                        self.assertRegex(stderr, _TIMESTAMPED_ERROR_RE)
                        lower = stderr.lower()
                        self.assertIn("checkpoint", lower)
                        self.assertIn("--task", lower)
                        self.assertIn("gate 1", lower)

            mock_t1.assert_not_called()
            mock_t2.assert_not_called()
            mock_g1.assert_not_called()
            mock_g2.assert_not_called()

    def test_task_flag_targeting_completed_checkpoint_also_errors_cleanly(self) -> None:
        plan_text = (
            "# Implementation Plan: Alpha Track\n\n"
            "## Phase 1: Core Module [checkpoint: deadbeef]\n"
            "- [x] Task: Write failing unit tests [commit: 1111111]\n"
            "- [x] Task: Implement widget [commit: 2222222]\n"
            "- [x] Task: Conductor - User Manual Verification 'Phase 1: Core Module' (Protocol in workflow.md) [commit: deadbeef]\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(Path(tmp) / "repo", tracks={"alpha-track_20261117": plan_text})
            rc, _stdout, stderr = _run_main(
                ["-C", str(root), "alpha-track_20261117", "--phase", "1", "--task", "3"]
            )
            self.assertEqual(rc, 1)
            self.assertRegex(stderr, _TIMESTAMPED_ERROR_RE)
            lower = stderr.lower()
            self.assertIn("checkpoint", lower)
            self.assertIn("--task", lower)
            self.assertIn("gate 1", lower)

    def test_task_flag_executes_single_regular_task_and_stops_before_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(Path(tmp) / "repo")
            with (
                patch.object(auto_cli, "dispatch_tier1_planning") as mock_t1,
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True) as mock_t2,
                patch.object(auto_cli, "dispatch_gate1_checkpoint") as mock_g1,
                patch.object(auto_cli, "dispatch_gate2_review") as mock_g2,
            ):
                rc, _stdout, stderr = _run_main(
                    [
                        "-C",
                        str(root),
                        "alpha-track_20261117",
                        "--phase",
                        "1",
                        "--task",
                        "2",
                        "--auto-recover",
                        "--skip-plan",
                    ]
                )

            self.assertEqual(rc, 0, msg=stderr)
            mock_t1.assert_not_called()
            mock_t2.assert_called_once()
            self.assertEqual(mock_t2.call_args.kwargs["task_num"], 2)
            self.assertTrue(mock_t2.call_args.kwargs["auto_recover"])
            self.assertTrue(mock_t2.call_args.kwargs["skip_plan"])
            mock_g1.assert_not_called()
            mock_g2.assert_not_called()

    def test_no_pending_tasks_and_all_phases_complete_exit_zero(self) -> None:
        completed_phase_plan = (
            "# Implementation Plan: Done Track\n\n"
            "## Phase 1: Core [checkpoint: abc1234]\n"
            "- [x] Task: Write tests [commit: 1111111]\n"
            "- [x] Task: Implement feature [commit: 2222222]\n"
            "- [x] Task: Conductor - User Manual Verification 'Phase 1: Core' (Protocol in workflow.md) [commit: abc1234]\n"
        )
        partial_phase_plan = (
            "# Implementation Plan: Partial Track\n\n"
            "## Phase 1: Core\n"
            "- [x] Task: Write tests [commit: 1111111]\n"
            "- [ ] Task: Implement feature\n"
            "- [ ] Task: Conductor - User Manual Verification 'Phase 1: Core' (Protocol in workflow.md)\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(
                Path(tmp) / "repo",
                tracks={
                    "partial-track": partial_phase_plan,
                    "done-track": completed_phase_plan,
                },
            )
            with (
                patch.object(auto_cli, "dispatch_tier1_planning") as mock_t1,
                patch.object(auto_cli, "dispatch_tier2_execution") as mock_t2,
                patch.object(auto_cli, "dispatch_gate1_checkpoint") as mock_g1,
                patch.object(auto_cli, "dispatch_gate2_review") as mock_g2,
            ):
                # 1. --task points to already-completed non-checkpoint task
                rc1, stdout1, stderr1 = _run_main(
                    ["-C", str(root), "partial-track", "--phase", "1", "--task", "1"]
                )
                self.assertEqual(rc1, 0, msg=stderr1)
                self.assertIn("No pending tasks", stdout1)

                # 2. --phase points to phase where all non-checkpoint tasks are done and checkpoint_sha is set
                rc2, stdout2, stderr2 = _run_main(["-C", str(root), "done-track", "--phase", "1"])
                self.assertEqual(rc2, 0, msg=stderr2)
                self.assertIn("No pending tasks", stdout2)

                # 3. Track where all phases are complete (no --phase flag)
                rc3, stdout3, stderr3 = _run_main(["-C", str(root), "done-track"])
                self.assertEqual(rc3, 0, msg=stderr3)
                self.assertIn("All phases complete", stdout3)

            mock_t1.assert_not_called()
            mock_t2.assert_not_called()
            mock_g1.assert_not_called()
            mock_g2.assert_not_called()


class TestTimingBrainDirAndModelPropagation(unittest.TestCase):
    """Verify timeout, heartbeat, brain-dir, model-matrix propagation, and runner log persistence."""

    def test_explicit_timeout_heartbeat_brain_dir_and_model_flags_forwarded(self) -> None:
        single_task_plan = (
            "# Implementation Plan: Single Task\n\n"
            "## Phase 1: Core\n"
            "- [ ] Task: Implement widget (Green phase)\n"
            "- [ ] Task: Conductor - User Manual Verification 'Phase 1: Core' (Protocol in workflow.md)\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(Path(tmp) / "repo", tracks={"alpha-track_20261117": single_task_plan})
            track_dir = root / "conductor" / "tracks" / "alpha-track_20261117"
            with (
                patch.dict(os.environ, _CLEAN_ENV_OVERRIDES, clear=False),
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True) as mock_t1,
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True) as mock_t2,
                patch.object(auto_cli, "dispatch_gate1_checkpoint", return_value="abc1234") as mock_g1,
                patch.object(auto_cli, "dispatch_gate2_review", return_value=_clean_review(track_dir, 1)) as mock_g2,
            ):
                rc, _stdout, stderr = _run_main(
                    [
                        "-C",
                        str(root),
                        "alpha-track_20261117",
                        "--timeout",
                        "20m",
                        "--heartbeat",
                        "15s",
                        "--brain-dir",
                        "/tmp/custom-brain",
                        "--model-family",
                        "fam-x",
                        "--plan-model",
                        "pm",
                        "--exec-model",
                        "em",
                        "--repair-model",
                        "rpm",
                        "--checkpoint-model",
                        "cm",
                        "--review-model",
                        "rm",
                    ]
                )

            self.assertEqual(rc, 0, msg=stderr)
            for mock_fn in (mock_t1, mock_t2, mock_g1, mock_g2):
                mock_fn.assert_called_once()
                kwargs = mock_fn.call_args.kwargs
                self.assertEqual(kwargs["timeout"], 1200.0)
                self.assertEqual(kwargs["cwd"], root.resolve())
                self.assertIsInstance(kwargs["profile"], RepoProfile)
                stream_cfg = kwargs["stream_config"]
                self.assertIsInstance(stream_cfg, TurnStreamConfig)
                self.assertTrue(stream_cfg.stream)
                self.assertEqual(stream_cfg.heartbeat_interval, 15.0)
                self.assertIsInstance(stream_cfg.logger, DualLogger)

            self.assertEqual(mock_t1.call_args.kwargs["plan_model"], "pm")
            self.assertEqual(mock_t2.call_args.kwargs["exec_model"], "em")
            self.assertEqual(mock_t2.call_args.kwargs["repair_model"], "rpm")
            self.assertEqual(mock_g1.call_args.kwargs["checkpoint_model"], "cm")
            self.assertEqual(mock_g2.call_args.kwargs["review_model"], "rm")
            self.assertEqual(mock_g2.call_args.kwargs["brain_dir"], Path("/tmp/custom-brain"))

    def test_omitted_timing_models_and_brain_dir_inherit_from_profile_toml_and_env(self) -> None:
        single_task_plan = (
            "# Implementation Plan: Profile Inheritance\n\n"
            "## Phase 1: Core\n"
            "- [ ] Task: Implement widget (Green phase)\n"
            "- [ ] Task: Conductor - User Manual Verification 'Phase 1: Core' (Protocol in workflow.md)\n"
        )
        profile_toml = (
            "[supervisor]\n"
            "default_timeout_seconds = 600.0\n"
            "default_heartbeat_interval = 12.0\n\n"
            "[models]\n"
            'family = "profile-fam"\n'
            'default_brain_dir = "/tmp/profile-brain"\n\n'
            "[models.roles]\n"
            'repair = "repair-fam"\n'
            'review = "review-fam"\n\n'
            "[models.efforts]\n"
            'plan = "xhigh"\n'
            'exec = "high"\n'
            'repair = "high"\n'
            'checkpoint = "low"\n'
            'review = "medium"\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(
                Path(tmp) / "repo",
                tracks={"alpha-track_20261117": single_task_plan},
                profile_toml=profile_toml,
            )
            track_dir = root / "conductor" / "tracks" / "alpha-track_20261117"

            # Run 1: Clean env inherits everything from profile.toml
            with (
                patch.dict(os.environ, _CLEAN_ENV_OVERRIDES, clear=False),
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True) as mock_t1,
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True) as mock_t2,
                patch.object(auto_cli, "dispatch_gate1_checkpoint", return_value="abc1234") as mock_g1,
                patch.object(auto_cli, "dispatch_gate2_review", return_value=_clean_review(track_dir, 1)) as mock_g2,
            ):
                rc1, _stdout1, stderr1 = _run_main(["-C", str(root), "alpha-track_20261117"])

            self.assertEqual(rc1, 0, msg=stderr1)
            self.assertEqual(mock_t1.call_args.kwargs["timeout"], 600.0)
            self.assertEqual(mock_t1.call_args.kwargs["stream_config"].heartbeat_interval, 12.0)
            self.assertEqual(mock_t1.call_args.kwargs["plan_model"], "profile-fam-xhigh")
            self.assertEqual(mock_t2.call_args.kwargs["exec_model"], "profile-fam-high")
            self.assertEqual(mock_t2.call_args.kwargs["repair_model"], "repair-fam-high")
            self.assertEqual(mock_g1.call_args.kwargs["checkpoint_model"], "profile-fam-low")
            self.assertEqual(mock_g2.call_args.kwargs["review_model"], "review-fam-medium")
            self.assertEqual(mock_g2.call_args.kwargs["brain_dir"], Path("/tmp/profile-brain"))

            # Run 2: Env overrides profile.toml
            env_overrides = {
                **_CLEAN_ENV_OVERRIDES,
                "CONDUCTOR_BRAIN_DIR": "/tmp/env-brain",
                "CONDUCTOR_EXEC_MODEL": "env-exec",
            }
            with (
                patch.dict(os.environ, env_overrides, clear=False),
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True),
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True) as mock_t2_env,
                patch.object(auto_cli, "dispatch_gate1_checkpoint", return_value="abc1234"),
                patch.object(auto_cli, "dispatch_gate2_review", return_value=_clean_review(track_dir, 1)) as mock_g2_env,
            ):
                rc2, _stdout2, stderr2 = _run_main(["-C", str(root), "alpha-track_20261117"])

            self.assertEqual(rc2, 0, msg=stderr2)
            self.assertEqual(mock_t2_env.call_args.kwargs["exec_model"], "env-exec")
            self.assertEqual(mock_g2_env.call_args.kwargs["brain_dir"], Path("/tmp/env-brain"))

            # Run 3: Explicit CLI flags override env
            with (
                patch.dict(os.environ, env_overrides, clear=False),
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True),
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True) as mock_t2_cli,
                patch.object(auto_cli, "dispatch_gate1_checkpoint", return_value="abc1234"),
                patch.object(auto_cli, "dispatch_gate2_review", return_value=_clean_review(track_dir, 1)) as mock_g2_cli,
            ):
                rc3, _stdout3, stderr3 = _run_main(
                    [
                        "-C",
                        str(root),
                        "alpha-track_20261117",
                        "--brain-dir",
                        "/tmp/cli-brain",
                        "--exec-model",
                        "cli-exec",
                    ]
                )

            self.assertEqual(rc3, 0, msg=stderr3)
            self.assertEqual(mock_t2_cli.call_args.kwargs["exec_model"], "cli-exec")
            self.assertEqual(mock_g2_cli.call_args.kwargs["brain_dir"], Path("/tmp/cli-brain"))

    def test_heartbeat_zero_disables_heartbeat_interval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(Path(tmp) / "repo")
            with (
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True) as mock_t1,
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True) as mock_t2,
            ):
                rc, _stdout, stderr = _run_main(
                    ["-C", str(root), "alpha-track_20261117", "--phase", "1", "--task", "1", "--heartbeat", "0"]
                )

            self.assertEqual(rc, 0, msg=stderr)
            self.assertEqual(mock_t1.call_args.kwargs["stream_config"].heartbeat_interval, 0.0)
            self.assertEqual(mock_t2.call_args.kwargs["stream_config"].heartbeat_interval, 0.0)

    def test_runner_log_persists_errors_and_banner_but_skipped_in_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(Path(tmp) / "repo")
            log_path = root / "conductor" / "tracks" / "alpha-track_20261117" / "logs" / "conductor-auto.log"

            rc_dry, _stdout_dry, stderr_dry = _run_main(["-C", str(root), "alpha-track_20261117", "--dry-run"])
            self.assertEqual(rc_dry, 0, msg=stderr_dry)
            self.assertFalse(log_path.exists())

            with (
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True),
                patch.object(
                    auto_cli,
                    "dispatch_tier2_execution",
                    side_effect=ProcessExecutionError("boom during exec"),
                ),
            ):
                rc, _stdout, stderr = _run_main(["-C", str(root), "alpha-track_20261117"])

            self.assertEqual(rc, 1)
            self.assertIn("boom during exec", stderr)
            self.assertTrue(log_path.is_file())
            log_text = log_path.read_text(encoding="utf-8")
            self.assertIn("Conductor Auto: alpha-track_20261117", log_text)
            self.assertRegex(log_text, _TIMESTAMPED_ERROR_RE)
            self.assertIn("ERROR: Conductor Auto Error: boom during exec", log_text)


class TestPhaseLifecycleReviewOnlyAndExitCodes(unittest.TestCase):
    """Verify full-phase lifecycle, `--review-only`, `--no-review`, and exit codes `0`/`1`/`2`."""

    @staticmethod
    def _multi_phase_plan() -> str:
        return (
            "# Implementation Plan: Multi-Phase Track\n\n"
            "## Phase 5: Core Engine\n"
            "- [ ] Task: Implement engine module (Green phase)\n"
            "- [ ] Task: Conductor - User Manual Verification 'Phase 5: Core Engine' (Protocol in workflow.md)\n\n"
            "## Phase 6: Secondary Engine\n"
            "- [ ] Task: Implement secondary module (Green phase)\n"
            "- [ ] Task: Conductor - User Manual Verification 'Phase 6: Secondary Engine' (Protocol in workflow.md)\n"
        )

    def test_full_phase_clean_review_exits_0_and_halts_at_phase_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(
                Path(tmp) / "repo",
                tracks={"alpha-track_20261117": self._multi_phase_plan()},
            )
            track_dir = root / "conductor" / "tracks" / "alpha-track_20261117"
            with (
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True) as mock_t1,
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True) as mock_t2,
                patch.object(auto_cli, "dispatch_gate1_checkpoint", return_value="abc1234") as mock_g1,
                patch.object(auto_cli, "dispatch_gate2_review", return_value=_clean_review(track_dir, 5)) as mock_g2,
            ):
                rc, stdout, stderr = _run_main(["-C", str(root), "alpha-track_20261117"])

            self.assertEqual(rc, 0, msg=stderr)
            mock_t1.assert_called_once()
            mock_t2.assert_called_once()
            mock_g1.assert_called_once()
            mock_g2.assert_called_once()
            self.assertEqual(mock_t1.call_args.kwargs["phase_num"], 5)
            self.assertEqual(mock_t2.call_args.kwargs["phase_num"], 5)
            self.assertEqual(mock_g1.call_args.kwargs["phase_num"], 5)
            self.assertEqual(mock_g2.call_args.kwargs["phase_num"], 5)
            self.assertIn("review passed cleanly", stdout)
            self.assertNotIn("agy --conversation", stdout)
            self.assertNotIn("agy --conversation", stderr)

    def test_medium_low_review_report_exits_0_with_non_blocking_message_and_resume_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(
                Path(tmp) / "repo",
                tracks={"alpha-track_20261117": self._multi_phase_plan()},
            )
            track_dir = root / "conductor" / "tracks" / "alpha-track_20261117"
            report_path = track_dir / "phase-5-review.md"
            report_path.write_text(
                "# Phase 5 Review\n\n"
                "### [Medium] Minor cleanup\n"
                "### [Low] Defensive check\n",
                encoding="utf-8",
            )

            with (
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True),
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True),
                patch.object(auto_cli, "dispatch_gate1_checkpoint", return_value="abc1234"),
                patch.object(
                    auto_cli,
                    "dispatch_gate2_review",
                    return_value=_clean_review(track_dir, 5, conv_id="conv-med-low"),
                ),
            ):
                rc, stdout, stderr = _run_main(["-C", str(root), "alpha-track_20261117"])

            self.assertEqual(rc, 0, msg=stderr)
            self.assertIn("non-blocking Medium/Low suggestions", stdout)
            self.assertIn("### [Medium] Minor cleanup", stdout)
            self.assertIn("### [Low] Defensive check", stdout)
            self.assertIn(
                'agy --conversation conv-med-low "Apply the review suggestions from phase-5-review.md"',
                stdout,
            )

    def test_non_severity_headings_starting_with_low_or_medium_stay_clean(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(
                Path(tmp) / "repo",
                tracks={"alpha-track_20261117": self._multi_phase_plan()},
            )
            track_dir = root / "conductor" / "tracks" / "alpha-track_20261117"
            report_path = track_dir / "phase-5-review.md"
            report_path.write_text(
                "# Phase 5 Review\n\n### Lowercase helper notes\n### Media assets\n",
                encoding="utf-8",
            )

            with (
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True),
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True),
                patch.object(auto_cli, "dispatch_gate1_checkpoint", return_value="abc1234"),
                patch.object(
                    auto_cli,
                    "dispatch_gate2_review",
                    return_value=_clean_review(track_dir, 5, conv_id="conv-clean"),
                ),
            ):
                rc, stdout, stderr = _run_main(["-C", str(root), "alpha-track_20261117"])

            self.assertEqual(rc, 0, msg=stderr)
            self.assertIn("review passed cleanly", stdout)
            self.assertNotIn("agy --conversation", stdout)

    def test_no_review_skips_gate2_and_exits_0(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(
                Path(tmp) / "repo",
                tracks={"alpha-track_20261117": self._multi_phase_plan()},
            )
            with (
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True),
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True),
                patch.object(auto_cli, "dispatch_gate1_checkpoint", return_value="abc1234") as mock_g1,
                patch.object(auto_cli, "dispatch_gate2_review") as mock_g2,
            ):
                rc, stdout, stderr = _run_main(["-C", str(root), "alpha-track_20261117", "--no-review"])

            self.assertEqual(rc, 0, msg=stderr)
            mock_g1.assert_called_once()
            mock_g2.assert_not_called()
            self.assertIn("--no-review", stdout)

    def test_critical_or_high_review_exits_2_and_prints_exact_resume_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(
                Path(tmp) / "repo",
                tracks={"alpha-track_20261117": self._multi_phase_plan()},
            )
            track_dir = root / "conductor" / "tracks" / "alpha-track_20261117"
            blocking_review = ReviewResult(
                report_path=track_dir / "phase-5-review.md",
                conversation_id="conv-999",
                has_critical_or_high=True,
                findings=("### [Critical] Broken invariant",),
                exit_code=2,
            )
            with (
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True),
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True),
                patch.object(auto_cli, "dispatch_gate1_checkpoint", return_value="abc1234"),
                patch.object(auto_cli, "dispatch_gate2_review", return_value=blocking_review),
            ):
                rc, stdout, stderr = _run_main(["-C", str(root), "alpha-track_20261117"])

            self.assertEqual(rc, 2)
            combined = f"{stdout}\n{stderr}"
            self.assertIn("### [Critical] Broken invariant", combined)
            self.assertIn(
                'agy --conversation conv-999 "Apply the review suggestions from phase-5-review.md"',
                stderr,
            )

    def test_gate1_failure_gate2_crash_and_unexpected_exception_exit_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(
                Path(tmp) / "repo",
                tracks={"alpha-track_20261117": self._multi_phase_plan()},
            )

            # Gate 1 raises SupervisorInvariantError -> exits 1 without calling Gate 2
            with (
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True),
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True),
                patch.object(
                    auto_cli,
                    "dispatch_gate1_checkpoint",
                    side_effect=SupervisorInvariantError("missing checkpoint note"),
                ),
                patch.object(auto_cli, "dispatch_gate2_review") as mock_g2,
            ):
                rc_g1, _stdout, stderr_g1 = _run_main(["-C", str(root), "alpha-track_20261117"])
            self.assertEqual(rc_g1, 1)
            self.assertIn("missing checkpoint note", stderr_g1)
            mock_g2.assert_not_called()

            # Gate 2 raises ProcessExecutionError -> exits 1
            with (
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True),
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True),
                patch.object(auto_cli, "dispatch_gate1_checkpoint", return_value="abc1234"),
                patch.object(
                    auto_cli,
                    "dispatch_gate2_review",
                    side_effect=ProcessExecutionError("review timed out"),
                ),
            ):
                rc_g2, _stdout, stderr_g2 = _run_main(["-C", str(root), "alpha-track_20261117"])
            self.assertEqual(rc_g2, 1)
            self.assertIn("review timed out", stderr_g2)

            # Unexpected RuntimeError during Tier 2, Gate 1, and Gate 2 -> caught, logged, exits 1
            for target_attr, err_msg in (
                ("dispatch_tier2_execution", "unexpected tier2 boom"),
                ("dispatch_gate1_checkpoint", "unexpected gate1 boom"),
                ("dispatch_gate2_review", "unexpected gate2 boom"),
            ):
                with self.subTest(target_attr=target_attr):
                    patches = {
                        "dispatch_tier1_planning": patch.object(auto_cli, "dispatch_tier1_planning", return_value=True),
                        "dispatch_tier2_execution": patch.object(auto_cli, "dispatch_tier2_execution", return_value=True),
                        "dispatch_gate1_checkpoint": patch.object(
                            auto_cli, "dispatch_gate1_checkpoint", return_value="abc1234"
                        ),
                        "dispatch_gate2_review": patch.object(
                            auto_cli,
                            "dispatch_gate2_review",
                            return_value=_clean_review(root / "conductor" / "tracks" / "alpha-track_20261117", 5),
                        ),
                    }
                    patches[target_attr] = patch.object(auto_cli, target_attr, side_effect=RuntimeError(err_msg))
                    with contextlib.ExitStack() as stack:
                        for cm in patches.values():
                            stack.enter_context(cm)
                        rc_unexp, _stdout, stderr_unexp = _run_main(["-C", str(root), "alpha-track_20261117"])
                    self.assertEqual(rc_unexp, 1)
                    self.assertRegex(stderr_unexp, _TIMESTAMPED_ERROR_RE)
                    self.assertIn(err_msg, stderr_unexp)

    def test_all_tasks_complete_without_checkpoint_advances_to_gate1_and_gate2_and_review_only_modes(self) -> None:
        # Part A: All non-checkpoint tasks complete, checkpoint_sha=None -> skips T1/T2, runs Gate 1 -> Gate 2
        awaiting_cp_plan = (
            "# Implementation Plan: Awaiting Checkpoint\n\n"
            "## Phase 1: Core\n"
            "- [x] Task: Write tests [commit: 1111111]\n"
            "- [x] Task: Implement feature [commit: 2222222]\n"
            "- [ ] Task: Conductor - User Manual Verification 'Phase 1: Core' (Protocol in workflow.md)\n"
        )
        # Part B: Phase 1 checkpointed + Review Fixes, Phase 2 pending
        checkpointed_plan = (
            "# Implementation Plan: Checkpointed Track\n\n"
            "## Phase 1: Core [checkpoint: abc1234]\n"
            "- [x] Task: Implement feature [commit: 1111111]\n"
            "- [x] Task: Conductor - User Manual Verification 'Phase 1: Core' (Protocol in workflow.md) [commit: abc1234]\n\n"
            "### Phase: Review Fixes\n"
            "- [x] Task: Apply review fixes [commit: 2222222]\n\n"
            "## Phase 2: Next\n"
            "- [ ] Task: Next feature\n"
        )
        # Part C: No phase has checkpoint_sha -> --review-only falls back to get_active_phase
        no_checkpoint_plan = (
            "# Implementation Plan: Uncheckpointed Track\n\n"
            "## Phase 1: First\n"
            "- [ ] Task: Pending task\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(
                Path(tmp) / "repo",
                tracks={
                    "awaiting-cp": awaiting_cp_plan,
                    "checkpointed": checkpointed_plan,
                    "no-cp": no_checkpoint_plan,
                },
            )
            # Part A
            with (
                patch.object(auto_cli, "dispatch_tier1_planning") as mock_t1,
                patch.object(auto_cli, "dispatch_tier2_execution") as mock_t2,
                patch.object(auto_cli, "dispatch_gate1_checkpoint", return_value="cp1111") as mock_g1,
                patch.object(
                    auto_cli,
                    "dispatch_gate2_review",
                    return_value=_clean_review(root / "conductor" / "tracks" / "awaiting-cp", 1),
                ) as mock_g2,
            ):
                rc_a, _stdout_a, stderr_a = _run_main(["-C", str(root), "awaiting-cp"])
            self.assertEqual(rc_a, 0, msg=stderr_a)
            mock_t1.assert_not_called()
            mock_t2.assert_not_called()
            mock_g1.assert_called_once()
            mock_g2.assert_called_once()

            # Part B: --review-only picks latest checkpointed phase (Phase 1)
            with (
                patch.object(auto_cli, "dispatch_tier1_planning") as mock_t1_b,
                patch.object(auto_cli, "dispatch_tier2_execution") as mock_t2_b,
                patch.object(auto_cli, "dispatch_gate1_checkpoint") as mock_g1_b,
                patch.object(
                    auto_cli,
                    "dispatch_gate2_review",
                    return_value=_clean_review(root / "conductor" / "tracks" / "checkpointed", 1),
                ) as mock_g2_b,
            ):
                rc_b, _stdout_b, stderr_b = _run_main(["-C", str(root), "checkpointed", "--review-only"])
            self.assertEqual(rc_b, 0, msg=stderr_b)
            mock_t1_b.assert_not_called()
            mock_t2_b.assert_not_called()
            mock_g1_b.assert_not_called()
            mock_g2_b.assert_called_once()
            self.assertEqual(mock_g2_b.call_args.kwargs["phase_num"], 1)

            # Part C: --review-only falls back to active phase when no phase has checkpoint_sha
            with patch.object(
                auto_cli,
                "dispatch_gate2_review",
                return_value=_clean_review(root / "conductor" / "tracks" / "no-cp", 1),
            ) as mock_g2_c:
                rc_c, _stdout_c, stderr_c = _run_main(["-C", str(root), "no-cp", "--review-only"])
            self.assertEqual(rc_c, 0, msg=stderr_c)
            mock_g2_c.assert_called_once()
            self.assertEqual(mock_g2_c.call_args.kwargs["phase_num"], 1)

            # Part D: --review-only --phase 1 --dry-run
            rc_d, stdout_d, stderr_d = _run_main(
                ["-C", str(root), "checkpointed", "--review-only", "--phase", "1", "--dry-run"]
            )
            self.assertEqual(rc_d, 0, msg=stderr_d)
            self.assertIn("[DRY-RUN] Would dispatch Gate 2 review", stdout_d)
            self.assertNotIn("Gate 1", stdout_d)


class TestDocsFastPathAndDryRun(unittest.TestCase):
    """Verify docs-only 2-turn fast-path, `--force-plan`/`--force-review` overrides, and `--dry-run` prefixes."""

    @staticmethod
    def _docs_phase_plan() -> str:
        return (
            "# Implementation Plan: Docs Phase\n\n"
            "## Phase 6: Documentation Sync\n"
            "- [ ] Task: Update README and architecture guide [exempt: docs]\n"
            "- [ ] Task: Conductor - User Manual Verification 'Phase 6: Documentation Sync' (Protocol in workflow.md)\n"
        )

    def test_docs_only_phase_skips_tier1_and_gate2_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(
                Path(tmp) / "repo",
                tracks={"docs-track": self._docs_phase_plan()},
            )
            with (
                patch.object(auto_cli, "dispatch_tier1_planning") as mock_t1,
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True) as mock_t2,
                patch.object(auto_cli, "dispatch_gate1_checkpoint", return_value="doc1234") as mock_g1,
                patch.object(auto_cli, "dispatch_gate2_review") as mock_g2,
            ):
                rc, stdout, stderr = _run_main(["-C", str(root), "docs-track"])

            self.assertEqual(rc, 0, msg=stderr)
            mock_t1.assert_not_called()
            mock_t2.assert_called_once()
            self.assertTrue(mock_t2.call_args.kwargs["skip_plan"])
            mock_g1.assert_called_once()
            mock_g2.assert_not_called()
            self.assertIn("Skipping Tier 1 planning", stdout)
            self.assertIn("Skipping Gate 2 review", stdout)
            self.assertIn("--force-review", stdout)

    def test_docs_only_phase_respects_force_plan_and_force_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(
                Path(tmp) / "repo",
                tracks={"docs-track": self._docs_phase_plan()},
            )
            track_dir = root / "conductor" / "tracks" / "docs-track"
            with (
                patch.object(auto_cli, "dispatch_tier1_planning", return_value=True) as mock_t1,
                patch.object(auto_cli, "dispatch_tier2_execution", return_value=True) as mock_t2,
                patch.object(auto_cli, "dispatch_gate1_checkpoint", return_value="doc1234") as mock_g1,
                patch.object(auto_cli, "dispatch_gate2_review", return_value=_clean_review(track_dir, 6)) as mock_g2,
            ):
                rc, _stdout, stderr = _run_main(
                    ["-C", str(root), "docs-track", "--force-plan", "--force-review"]
                )

            self.assertEqual(rc, 0, msg=stderr)
            mock_t1.assert_called_once()
            self.assertTrue(mock_t1.call_args.kwargs["force_plan"])
            mock_t2.assert_called_once()
            self.assertFalse(mock_t2.call_args.kwargs["skip_plan"])
            mock_g1.assert_called_once()
            mock_g2.assert_called_once()

    def test_dry_run_docs_only_phase_logs_2_turn_fast_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(
                Path(tmp) / "repo",
                tracks={"docs-track": self._docs_phase_plan()},
            )
            with (
                patch.object(auto_cli, "dispatch_tier1_planning") as mock_t1,
                patch.object(auto_cli, "dispatch_tier2_execution") as mock_t2,
                patch.object(auto_cli, "dispatch_gate1_checkpoint") as mock_g1,
                patch.object(auto_cli, "dispatch_gate2_review") as mock_g2,
            ):
                rc, stdout, stderr = _run_main(["-C", str(root), "docs-track", "--dry-run"])

            self.assertEqual(rc, 0, msg=stderr)
            mock_t1.assert_not_called()
            mock_t2.assert_not_called()
            mock_g1.assert_not_called()
            mock_g2.assert_not_called()
            self.assertIn("[DRY-RUN] Would skip Tier 1 planning", stdout)
            self.assertIn("[DRY-RUN] Would dispatch Tier 2 execution", stdout)
            self.assertIn("[DRY-RUN] Would dispatch Gate 1 checkpoint", stdout)
            self.assertIn("[DRY-RUN] Would skip Gate 2 review", stdout)
            self.assertIn("--force-review", stdout)

    def test_dry_run_non_docs_phase_prefixes_all_logs_with_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_synthetic_repo(Path(tmp) / "repo")
            rc, stdout, stderr = _run_main(["-C", str(root), "alpha-track_20261117", "--dry-run"])

            self.assertEqual(rc, 0, msg=stderr)
            self.assertIn("[DRY-RUN] Would dispatch Tier 1 planning", stdout)
            self.assertIn("[DRY-RUN] Would dispatch Tier 2 execution", stdout)
            self.assertIn("[DRY-RUN] Would dispatch Gate 1 checkpoint", stdout)
            self.assertIn("[DRY-RUN] Would dispatch Gate 2 review", stdout)
            self.assertNotIn("Dispatching Tier 1 planning", stdout)


if __name__ == "__main__":
    unittest.main()
