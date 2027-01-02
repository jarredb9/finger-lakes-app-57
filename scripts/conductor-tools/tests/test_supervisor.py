"""Unit tests for `conductor_tools.supervisor` post-turn verification gates."""

from __future__ import annotations

import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import quote

from conductor_tools import git_scope, models, parser, strategy
import conductor_tools.supervisor as supervisor
from conductor_tools.models import (
    GitTreeDirtyError,
    PlanInvariantError,
    ProcessExecutionError,
    SupervisorInvariantError,
    TaskBlueprint,
    TaskInfo,
)
from conductor_tools.profile import (
    ExemptRule,
    PathRules,
    RepoProfile,
    SafetyProfile,
    SuiteConfig,
    SupervisorProfile,
    TypeCheckProfile,
)


def _git(cwd: Path, *args: str) -> str:
    """Run a git command inside an isolated temporary repository."""
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def _init_git_repo(root: Path, branch: str = "main") -> Path:
    """Initialize an isolated git repo with local author metadata."""
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init")
    _git(root, "checkout", "-B", branch)
    _git(root, "config", "user.name", "Test User")
    _git(root, "config", "user.email", "test@example.com")
    return root


def _commit_file(root: Path, rel_path: str, content: str, message: str) -> str:
    """Create or update a file and commit it, returning the 7-char short SHA."""
    target = root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(root, "add", rel_path)
    _git(root, "commit", "-m", message)
    return _git(root, "rev-parse", "--short=7", "HEAD")


def _completed_proc(
    returncode: int = 0,
    stdout: str = "",
    stderr: str = "",
    args: list[str] | str = "cmd",
) -> subprocess.CompletedProcess[str]:
    """Build a synthetic `subprocess.CompletedProcess` result."""
    return subprocess.CompletedProcess(
        args=args,
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


def _make_synthetic_ts_py_profile() -> RepoProfile:
    """Build a synthetic TypeScript + Python `RepoProfile` with zero repo-specific paths."""
    return RepoProfile(
        type_check=TypeCheckProfile(
            cmd="npm run type-check",
            extensions=(".ts", ".tsx"),
            check_tokens=("type-check", "check-types", "tsc"),
        ),
        suites=(
            SuiteConfig(
                name="unit_ts",
                full_cmd="npm test",
                targeted_cmd="npm test -- {files}",
                path_prefixes=("src/", "app/", "lib/"),
                path_suffixes=(".ts", ".tsx"),
                include_in_full_suite=True,
                is_python=False,
            ),
            SuiteConfig(
                name="python_pkg",
                full_cmd="python3.12 -m unittest discover -s pkg/tests -t pkg",
                targeted_cmd="python3.12 -m unittest {files}",
                path_prefixes=("pkg/",),
                path_suffixes=(".py",),
                include_in_full_suite=True,
                is_python=True,
            ),
        ),
        exempt={
            "docs": ExemptRule(
                commands=("git diff --name-only",),
                commit_prefix="docs",
                instruction="- Verify documentation changes with git diff --name-only.",
                diff_extensions=(".md", ".markdown"),
                require_non_empty_diff=True,
            ),
            "ui": ExemptRule(
                commands=("npm run build",),
                commit_prefix="style",
                instruction="- Verify UI build passes.",
            ),
            "infra": ExemptRule(
                commands=("npm run lint",),
                commit_prefix="chore",
                instruction="- Verify infra lint passes.",
            ),
            "types": ExemptRule(
                commands=("npm run type-check",),
                commit_prefix="types",
                instruction="- Verify type-check passes.",
            ),
        },
        paths=PathRules(
            test_dirs=("tests", "test", "__tests__"),
            code_prefixes=("src/", "app/", "lib/", "pkg/", "scripts/", "tests/"),
        ),
        supervisor=SupervisorProfile(
            static_analysis_prefixes=("eslint", "tsc", "ruff", "mypy", "npm run lint"),
            default_test_cmd="npm test",
        ),
        safety=SafetyProfile(
            command_prefixes=(
                "npm ",
                "npx ",
                "pytest ",
                "python3",
                "python3.12",
            ),
            allowed_verification_tokens=(
                "pytest",
                "unittest",
                "py_compile",
                "npm test",
                "npm run test",
                "npm run lint",
                "npm run build",
                "npm run type-check",
            ),
        ),
    )


def _write_valid_blueprint(
    plan_path: Path,
    *,
    target_paths: tuple[str, ...] = ("src/app.py",),
    commands: tuple[str, ...] = ("python3.12 -m unittest discover -s tests",),
) -> Path:
    """Write a structurally valid Tier 1 task blueprint file."""
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    target_lines = "\n".join(f"- **Path:** `{p}`" for p in target_paths)
    cmd_block = "\n".join(commands)
    content = (
        "# Implementation Plan\n\n"
        "## 2. Target Files\n\n"
        f"{target_lines}\n\n"
        "## 5. Execution Verification Protocol\n\n"
        "```bash\n"
        f"{cmd_block}\n"
        "```\n"
    )
    plan_path.write_text(content, encoding="utf-8")
    return plan_path


# ---------------------------------------------------------------------------
# 4.1 Module Contract & Thin Git-Audit Delegation Smoke Checks
# ---------------------------------------------------------------------------


class TestSupervisorModuleContract(unittest.TestCase):
    """Verify exact seam re-exports and thin git-audit delegation smoke checks."""

    def test_exception_classes_reused_without_redeclaration(self) -> None:
        self.assertIs(supervisor.PlanInvariantError, models.PlanInvariantError)
        self.assertIs(supervisor.ProcessExecutionError, models.ProcessExecutionError)
        self.assertIs(supervisor.SupervisorInvariantError, models.SupervisorInvariantError)
        self.assertIs(supervisor.GitTreeDirtyError, models.GitTreeDirtyError)

    def test_git_scope_parser_and_strategy_helpers_reexported_by_identity(self) -> None:
        self.assertIs(supervisor.audit_git_commit_and_notes, git_scope.audit_git_commit_and_notes)
        self.assertIs(
            supervisor.verify_checkpoint_commit_and_notes,
            git_scope.verify_checkpoint_commit_and_notes,
        )
        self.assertIs(
            supervisor.check_working_tree_cleanliness,
            git_scope.check_working_tree_cleanliness,
        )
        self.assertIs(supervisor.normalize_repo_path, git_scope.normalize_repo_path)
        self.assertIs(supervisor.is_ephemeral_supervisor_path, git_scope.is_ephemeral_supervisor_path)
        self.assertIs(supervisor.is_supervisor_log_path, git_scope.is_supervisor_log_path)

        self.assertIs(supervisor.is_metadata_path, parser.is_metadata_path)
        self.assertIs(supervisor.is_test_file, parser.is_test_file)

        self.assertIs(supervisor.parse_verification_commands, strategy.parse_verification_commands)
        self.assertIs(supervisor.is_static_analysis_cmd, strategy.is_static_analysis_cmd)
        self.assertIs(supervisor.is_type_check_cmd, strategy.is_type_check_cmd)

    def test_thin_git_audit_and_checkpoint_delegation_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = _init_git_repo(Path(tmpdir) / "repo")
            plan_rel = "conductor/tracks/demo/plan.md"
            plan_path = root / plan_rel

            base_sha = _commit_file(
                root,
                plan_rel,
                "# Plan\n\n## Phase 1: Core\n- [ ] Task: Add widget\n",
                "chore(init): seed track plan",
            )

            task_sha = _commit_file(
                root,
                "src/widget.py",
                "def widget() -> int:\n    return 1\n",
                "feat(demo): add widget",
            )
            _git(
                root,
                "notes",
                "add",
                "-m",
                "Task: Phase 1 Task 1\nSummary: Added widget\nFiles: src/widget.py\nRationale: Demo",
                task_sha,
            )

            _commit_file(
                root,
                plan_rel,
                f"# Plan\n\n## Phase 1: Core\n- [x] Task: Add widget [commit: {task_sha}]\n",
                "conductor(plan): mark Phase 1 Task 1 complete",
            )

            task_info = TaskInfo(
                task_num=1,
                description="Add widget",
                status="complete",
                status_char="x",
                is_checkpoint=False,
                commit_sha=task_sha,
            )
            self.assertTrue(
                supervisor.audit_git_commit_and_notes(
                    task_info,
                    task_sha,
                    plan_path,
                    cwd=root,
                    base_sha=base_sha,
                )
            )

            cp_sha = _commit_file(
                root,
                "src/checkpoint_marker.txt",
                "verified\n",
                "conductor(checkpoint): Checkpoint end of Phase 1",
            )
            _git(
                root,
                "notes",
                "add",
                "-m",
                "Checkpoint verified for Phase 1.",
                cp_sha,
            )
            _commit_file(
                root,
                plan_rel,
                (
                    f"# Plan\n\n## Phase 1: Core [checkpoint: {cp_sha}]\n"
                    f"- [x] Task: Add widget [commit: {task_sha}]\n"
                ),
                "conductor(plan): record Phase 1 checkpoint",
            )

            verified_cp = supervisor.verify_checkpoint_commit_and_notes(
                1,
                plan_path,
                cwd=root,
                base_sha=base_sha,
            )
            self.assertEqual(verified_cp, cp_sha)


# ---------------------------------------------------------------------------
# 4.2 Plan Cache & Tier 1 Post-Plan Invariants
# ---------------------------------------------------------------------------


class TestPlanCacheAndPostPlanInvariants(unittest.TestCase):
    """Verify structural `check_plan_cache` and `assert_post_plan_invariants` gates."""

    def test_check_plan_cache_structural_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            track_dir = Path(tmpdir) / "conductor" / "tracks" / "demo"
            track_dir.mkdir(parents=True)
            expected_path = track_dir / "phase-3-task-1-plan.md"

            # Missing file
            self.assertEqual(supervisor.check_plan_cache(track_dir, 3, 1), (False, expected_path))

            # 0-byte empty file
            expected_path.write_text("", encoding="utf-8")
            self.assertEqual(supervisor.check_plan_cache(track_dir, 3, 1), (False, expected_path))

            # Whitespace-only file
            expected_path.write_text("   \n\t\n", encoding="utf-8")
            self.assertEqual(supervisor.check_plan_cache(track_dir, 3, 1), (False, expected_path))

            # Prose/heading-only file (TaskBlueprint.is_empty is True)
            expected_path.write_text("# Implementation Plan\nNotes only.\n", encoding="utf-8")
            self.assertEqual(supervisor.check_plan_cache(track_dir, 3, 1), (False, expected_path))

            # Structurally valid blueprint (target path + verification command)
            _write_valid_blueprint(expected_path)
            self.assertEqual(supervisor.check_plan_cache(track_dir, 3, 1), (True, expected_path))

            # Valid blueprint with force_plan=True bypasses cache
            self.assertEqual(
                supervisor.check_plan_cache(track_dir, 3, 1, force_plan=True),
                (False, expected_path),
            )

    def test_assert_post_plan_invariants_rejects_empty_and_prose_blueprints(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "repo"
            track_dir = root / "conductor" / "tracks" / "demo"
            track_dir.mkdir(parents=True)
            plan_path = track_dir / "phase-3-task-1-plan.md"

            cases = [
                ("missing", None),
                ("empty", ""),
                ("whitespace", "   \n\t\n"),
                ("prose_only", "# Implementation Plan\nNotes only.\n"),
            ]
            for label, content in cases:
                with self.subTest(case=label):
                    if content is None:
                        if plan_path.exists():
                            plan_path.unlink()
                    else:
                        plan_path.write_text(content, encoding="utf-8")
                    with patch(
                        "conductor_tools.supervisor.subprocess.run",
                        return_value=_completed_proc(
                            0, stdout="?? conductor/tracks/demo/phase-3-task-1-plan.md\n"
                        ),
                    ):
                        with self.assertRaises(PlanInvariantError):
                            supervisor.assert_post_plan_invariants(track_dir, 3, 1, cwd=root)

    def test_assert_post_plan_invariants_accepts_planned_nonexistent_cd_and_env_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "repo"
            track_dir = root / "conductor" / "tracks" / "demo"
            plan_path = track_dir / "phase-3-task-1-plan.md"
            _write_valid_blueprint(
                plan_path,
                target_paths=("scripts/new-pkg/mod.py",),
                commands=(
                    'PYTHONPATH=scripts/new-pkg python3.12 -c "print(\'a && b\')"',
                    "cd scripts/new-pkg && python3.12 -m unittest",
                ),
            )
            self.assertFalse((root / "scripts" / "new-pkg").exists())

            porcelain = (
                "?? conductor/tracks/demo/phase-3-task-1-plan.md\n"
                "?? conductor/tracks/demo/logs/\n"
                "?? conductor/tracks/demo/logs/conductor-auto.log\n"
            )
            with patch(
                "conductor_tools.supervisor.subprocess.run",
                return_value=_completed_proc(0, stdout=porcelain),
            ):
                supervisor.assert_post_plan_invariants(track_dir, 3, 1, cwd=root)

    def test_assert_post_plan_invariants_rejects_unsupported_shell_syntax(self) -> None:
        invalid_commands = [
            ("pipe", "pytest | tee out.log"),
            ("redirect_out", "pytest > out.log"),
            ("redirect_in", "pytest < in.txt"),
            ("semicolon", "pytest; echo done"),
            ("or_chain", "pytest || true"),
            ("background_amp", "pytest &"),
            ("export_builtin", "export FOO=1 && pytest"),
            ("env_prefixed_export", "FOO=1 export BAR=2 && pytest"),
            ("bare_env_assignment", "PYTHONPATH=src"),
            ("escaping_cd", "cd ../outside && pytest"),
            ("tilde_cd", "cd ~ && pytest"),
            ("flag_cd", "cd -L scripts && pytest"),
            ("env_prefixed_cd", "FOO=1 cd scripts && pytest"),
            ("leading_and", "&& pytest"),
            ("trailing_and", "pytest &&"),
            ("double_and", "pytest && && echo hi"),
            ("trailing_comment_after_and", "pytest && # trailing comment"),
            ("unterminated_quote", 'pytest -k "unclosed'),
            ("dollar_subshell", "pytest $(echo tests)"),
            ("backtick_subshell", "pytest `echo tests`"),
            ("blocked_ld_preload", "LD_PRELOAD=/tmp/x.so pytest"),
            ("blocked_dyld_library_path", "DYLD_LIBRARY_PATH=/tmp pytest"),
            ("blocked_bash_env", "BASH_ENV=/tmp/env.sh pytest"),
            ("blocked_env", "ENV=/tmp/env.sh pytest"),
            ("blocked_pythoninspect", "PYTHONINSPECT=1 pytest"),
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "repo"
            track_dir = root / "conductor" / "tracks" / "demo"
            plan_path = track_dir / "phase-3-task-1-plan.md"

            for label, bad_cmd in invalid_commands:
                with self.subTest(case=label, cmd=bad_cmd):
                    _write_valid_blueprint(plan_path, commands=(bad_cmd,))
                    with patch(
                        "conductor_tools.supervisor.subprocess.run",
                        return_value=_completed_proc(
                            0, stdout="?? conductor/tracks/demo/phase-3-task-1-plan.md\n"
                        ),
                    ):
                        with self.assertRaises(PlanInvariantError):
                            supervisor.assert_post_plan_invariants(track_dir, 3, 1, cwd=root)

    def test_assert_post_plan_invariants_working_tree_purity_and_custom_log_patterns(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "repo"
            track_dir = root / "conductor" / "tracks" / "demo"
            plan_path = track_dir / "phase-3-task-1-plan.md"
            _write_valid_blueprint(plan_path)

            custom_profile = RepoProfile(
                paths=PathRules(
                    log_patterns=(r"^var/supervisor-logs(?:/.*)?$",),
                )
            )
            allowed_porcelain = (
                "?? conductor/tracks/demo/phase-3-task-1-plan.md\n"
                "?? var/supervisor-logs/turn.log\n"
            )
            with patch(
                "conductor_tools.supervisor.subprocess.run",
                return_value=_completed_proc(0, stdout=allowed_porcelain),
            ):
                supervisor.assert_post_plan_invariants(
                    track_dir, 3, 1, cwd=root, profile=custom_profile
                )

            dirty_cases = [
                ("production_code", " M src/service.ts\n", "src/service.ts"),
                ("tracks_registry", " M conductor/tracks.md\n", "conductor/tracks.md"),
                ("non_target_docs", "?? docs/foo.md\n", "docs/foo.md"),
                (
                    "other_task_plan",
                    "?? conductor/tracks/demo/phase-3-task-2-plan.md\n",
                    "phase-3-task-2-plan.md",
                ),
                (
                    "phase_review_file",
                    "?? conductor/tracks/demo/phase-3-review.md\n",
                    "phase-3-review.md",
                ),
            ]
            for label, dirty_line, expected_fragment in dirty_cases:
                with self.subTest(case=label):
                    porcelain = (
                        "?? conductor/tracks/demo/phase-3-task-1-plan.md\n" + dirty_line
                    )
                    with patch(
                        "conductor_tools.supervisor.subprocess.run",
                        return_value=_completed_proc(0, stdout=porcelain),
                    ):
                        with self.assertRaises(PlanInvariantError) as ctx:
                            supervisor.assert_post_plan_invariants(track_dir, 3, 1, cwd=root)
                        self.assertIn(expected_fragment, str(ctx.exception))


# ---------------------------------------------------------------------------
# 4.3 `parse_test_failure_markers`
# ---------------------------------------------------------------------------


class TestParseTestFailureMarkers(unittest.TestCase):
    """Verify Red-phase failure-marker parsing and `RepoProfile.paths`-driven target scoping."""

    def test_standard_assertion_markers_accepted(self) -> None:
        jest_out = (
            "FAIL src/widget.test.ts\n"
            "  expect(received).toEqual(expected)\n"
            "  Expected: 42\n"
            "  Received: 0\n"
        )
        ok, _ = supervisor.parse_test_failure_markers(jest_out)
        self.assertTrue(ok)

        py_out = (
            "======================================================================\n"
            "FAIL: test_feature (tests.test_widget.TestWidget)\n"
            "AssertionError: 1 != 2\n"
        )
        ok, _ = supervisor.parse_test_failure_markers(py_out)
        self.assertTrue(ok)

        deno_out = (
            "ERROR: Missing webhook secret in test environment\n"
            "test_webhook_handler ... FAILED (8ms)\n"
            "FAILED | 0 passed | 3 failed\n"
        )
        ok, _ = supervisor.parse_test_failure_markers(deno_out)
        self.assertTrue(ok)

    def test_hard_syntax_and_load_errors_rejected_without_expected_targets(self) -> None:
        rejected_outputs = [
            ("syntax_error", "SyntaxError: invalid syntax"),
            ("indentation_error", "IndentationError: unexpected indent"),
            ("reference_error", "ReferenceError: foo is not defined"),
            ("cannot_find_module", "Cannot find module '@/lib/missing'"),
            ("import_error", "ImportError: cannot import name 'x' from 'pkg.mod'"),
            ("module_not_found", "ModuleNotFoundError: No module named 'pkg.mod'"),
            ("ts2322", "src/a.ts(10,5): error TS2322: Type 'string' is not assignable to type 'number'."),
            (
                "unittest_error_traceback",
                "ERROR: test_broken (tests.test_mod.TestSuite)\nTypeError: boom\n",
            ),
            ("no_markers", "All quiet"),
        ]
        for label, output in rejected_outputs:
            with self.subTest(case=label):
                ok, _ = supervisor.parse_test_failure_markers(output)
                self.assertFalse(ok)

    def test_target_scoped_missing_module_and_symbol_accepted(self) -> None:
        py_loader = (
            "======================================================================\n"
            "ERROR: tests.test_models (unittest.loader._FailedTest.tests.test_models)\n"
            "----------------------------------------------------------------------\n"
            "ImportError: Failed to import test module: tests.test_models\n"
            "Traceback (most recent call last):\n"
            "ModuleNotFoundError: No module named 'conductor_tools.models'\n"
        )
        ok, _ = supervisor.parse_test_failure_markers(
            py_loader,
            expected_targets=["models.py", "profile.py"],
        )
        self.assertTrue(ok)

        py_symbol_miss = (
            "ERROR: tests.test_parser (unittest.loader._FailedTest.tests.test_parser)\n"
            "ImportError: cannot import name 'parse_track_plan' from 'conductor_tools.parser'\n"
        )
        ok, _ = supervisor.parse_test_failure_markers(
            py_symbol_miss,
            expected_targets=["conductor_tools.parser"],
        )
        self.assertTrue(ok)

        for label, ts_out in [
            ("jest_cannot_find", "Cannot find module '@/lib/newSeam' from 'lib/__tests__/newSeam.test.ts'"),
            ("ts2307", "lib/__tests__/newSeam.test.ts(1,20): error TS2307: Cannot find module '@/lib/newSeam'."),
        ]:
            with self.subTest(case=label):
                ok, _ = supervisor.parse_test_failure_markers(
                    ts_out,
                    expected_targets=["lib/newSeam.ts"],
                )
                self.assertTrue(ok)

    def test_target_scoped_rejections(self) -> None:
        # Hard syntax / non-TS2307 errors rejected even alongside matching ModuleNotFoundError
        for label, hard_err in [
            ("syntax", "SyntaxError: invalid syntax"),
            ("indentation", "IndentationError: unexpected indent"),
            ("reference", "ReferenceError: x is not defined"),
            ("ts2322", "error TS2322: Type 'number' is not assignable to type 'string'"),
        ]:
            with self.subTest(case=label):
                combined = (
                    "ModuleNotFoundError: No module named 'conductor_tools.models'\n"
                    f"{hard_err}\n"
                )
                ok, _ = supervisor.parse_test_failure_markers(
                    combined,
                    expected_targets=["models.py"],
                )
                self.assertFalse(ok)

        # Untargeted module rejected
        ok, _ = supervisor.parse_test_failure_markers(
            "ModuleNotFoundError: No module named 'nonexistent_pkg'\n",
            expected_targets=["models.py"],
        )
        self.assertFalse(ok)

        # Test-module / test-helper import rejected even if filename is in expected_targets
        ok, _ = supervisor.parse_test_failure_markers(
            "ModuleNotFoundError: No module named 'tests.missing_helper'\n",
            expected_targets=["missing_helper.py"],
        )
        self.assertFalse(ok)

        custom_profile = RepoProfile(paths=PathRules(test_dirs=("specs",)))
        ok, _ = supervisor.parse_test_failure_markers(
            "ModuleNotFoundError: No module named 'specs.helper'\n",
            expected_targets=["helper.py"],
            profile=custom_profile,
        )
        self.assertFalse(ok)

        # Mixed output: valid loader ModuleNotFoundError + non-loader unittest ERROR traceback
        mixed_out = (
            "ERROR: tests.test_models (unittest.loader._FailedTest.tests.test_models)\n"
            "ModuleNotFoundError: No module named 'conductor_tools.models'\n"
            "ERROR: test_broken (tests.test_other.TestOther)\n"
            "KeyError: 'id'\n"
        )
        ok, _ = supervisor.parse_test_failure_markers(
            mixed_out,
            expected_targets=["models.py"],
        )
        self.assertFalse(ok)

    def test_work_dir_dotted_package_fallback_driven_by_profile_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            work_dir = Path(tmpdir)
            # Non-test package with __init__.py
            (work_dir / "acme_pkg").mkdir()
            (work_dir / "acme_pkg" / "__init__.py").write_text("", encoding="utf-8")
            # Directory without __init__.py listed in code_prefixes
            (work_dir / "crates").mkdir()
            # Directory without __init__.py NOT listed in code_prefixes
            (work_dir / "orphan").mkdir()
            # Package inside a test directory only
            (work_dir / "tests" / "helper_pkg").mkdir(parents=True)
            (work_dir / "tests" / "helper_pkg" / "__init__.py").write_text("", encoding="utf-8")
            # Packages inside vendor/virtualenv/VCS directories must be pruned
            (work_dir / "node_modules" / "vendor_pkg").mkdir(parents=True)
            (work_dir / "node_modules" / "vendor_pkg" / "__init__.py").write_text("", encoding="utf-8")
            (work_dir / ".venv" / "lib" / "site_pkg").mkdir(parents=True)
            (work_dir / ".venv" / "lib" / "site_pkg" / "__init__.py").write_text("", encoding="utf-8")

            profile = RepoProfile(
                paths=PathRules(
                    code_prefixes=("src/", "crates/"),
                    test_dirs=("tests",),
                )
            )

            # Accepted: acme_pkg/__init__.py exists (non-test)
            ok, _ = supervisor.parse_test_failure_markers(
                "ModuleNotFoundError: No module named 'acme_pkg.engine'\n",
                expected_targets=[],
                work_dir=work_dir,
                profile=profile,
            )
            self.assertTrue(ok)

            # Accepted: crates/ exists and is in profile.paths.code_prefixes (even when expected_targets only has test file)
            ok, _ = supervisor.parse_test_failure_markers(
                "ModuleNotFoundError: No module named 'crates.parser'\n",
                expected_targets=["tests/test_core.py"],
                work_dir=work_dir,
                profile=profile,
            )
            self.assertTrue(ok)

            # Rejected: orphan/ has no __init__.py and is not in profile.paths.code_prefixes
            ok, _ = supervisor.parse_test_failure_markers(
                "ModuleNotFoundError: No module named 'orphan.mod'\n",
                expected_targets=[],
                work_dir=work_dir,
                profile=profile,
            )
            self.assertFalse(ok)

            # Rejected: helper_pkg/__init__.py exists only inside tests/
            ok, _ = supervisor.parse_test_failure_markers(
                "ModuleNotFoundError: No module named 'helper_pkg.sub'\n",
                expected_targets=[],
                work_dir=work_dir,
                profile=profile,
            )
            self.assertFalse(ok)

            # Rejected: packages inside node_modules/ or .venv/ are pruned
            for pruned_mod in ("vendor_pkg.sub", "site_pkg.sub"):
                with self.subTest(pruned_mod=pruned_mod):
                    ok, _ = supervisor.parse_test_failure_markers(
                        f"ModuleNotFoundError: No module named '{pruned_mod}'\n",
                        expected_targets=[],
                        work_dir=work_dir,
                        profile=profile,
                    )
                    self.assertFalse(ok)

    def test_case_insensitive_legacy_failure_markers(self) -> None:
        ok, _ = supervisor.parse_test_failure_markers("expected: 42\nreceived: 0\n")
        self.assertTrue(ok)
        ok, _ = supervisor.parse_test_failure_markers("cannot find module '@/lib/foo'\n")
        self.assertFalse(ok)

    def test_target_scoped_ts_and_deno_missing_export_markers(self) -> None:
        repo_root = Path("/workspace/repo")
        targets = ["pkg/shared/auth.ts"]
        accepted_cases = [
            (
                "ts2305_tsc",
                'tests/auth.test.ts(1,10): error TS2305: Module \'"../pkg/shared/auth"\' has no exported member \'requireAuth\'.',
            ),
            (
                "ts2305_deno",
                'TS2305 [ERROR]: Module \'"file:///workspace/repo/pkg/shared/auth.ts"\' has no exported member \'requireAuth\'.',
            ),
            (
                "ts2614_tsc",
                'tests/auth.test.ts(1,10): error TS2614: Module \'"../pkg/shared/auth"\' has no exported member \'default\'. Did you mean to use \'import auth from "../pkg/shared/auth"\' instead?',
            ),
            (
                "ts2614_deno",
                'TS2614 [ERROR]: Module \'"file:///workspace/repo/pkg/shared/auth.ts"\' has no exported member \'requireAuth\'.',
            ),
            (
                "ts2724_tsc",
                'tests/auth.test.ts(1,10): error TS2724: \'"../pkg/shared/auth"\' has no exported member named \'requireAuth\'. Did you mean \'verifyAuth\'?',
            ),
            (
                "ts2724_deno",
                'TS2724 [ERROR]: \'"file:///workspace/repo/pkg/shared/auth.ts"\' has no exported member named \'requireAuth\'. Did you mean \'verifyAuth\'?',
            ),
            (
                "ts2307_deno",
                "TS2307 [ERROR]: Cannot find module 'file:///workspace/repo/pkg/shared/auth.ts' or its corresponding type declarations.",
            ),
        ]
        for label, output in accepted_cases:
            with self.subTest(case=label):
                ok, _ = supervisor.parse_test_failure_markers(
                    output,
                    expected_targets=targets,
                    work_dir=repo_root,
                )
                self.assertTrue(ok)

        rejected_without_targets = [
            (
                "ts2305_tsc_no_targets",
                'tests/auth.test.ts(1,10): error TS2305: Module \'"../pkg/shared/auth"\' has no exported member \'requireAuth\'.',
            ),
            (
                "ts2305_deno_no_targets",
                'TS2305 [ERROR]: Module \'"file:///workspace/repo/pkg/shared/auth.ts"\' has no exported member \'requireAuth\'.',
            ),
            (
                "ts2614_deno_no_targets",
                'TS2614 [ERROR]: Module \'"file:///workspace/repo/pkg/shared/auth.ts"\' has no exported member \'requireAuth\'.',
            ),
            (
                "ts2724_deno_no_targets",
                'TS2724 [ERROR]: \'"file:///workspace/repo/pkg/shared/auth.ts"\' has no exported member named \'requireAuth\'. Did you mean \'verifyAuth\'?',
            ),
        ]
        for label, output in rejected_without_targets:
            with self.subTest(case=label):
                ok, _ = supervisor.parse_test_failure_markers(
                    output,
                    expected_targets=None,
                    work_dir=repo_root,
                )
                self.assertFalse(ok)

    def test_all_occurrences_fail_closed_for_ts_and_esm_diagnostics(self) -> None:
        repo_root = Path("/workspace/repo")
        default_targets = ["pkg/shared/auth.ts"]
        cases: list[tuple[str, str, list[str] | None]] = [
            (
                "ts2305_target_plus_non_target",
                (
                    'tests/auth.test.ts(1,10): error TS2305: Module \'"../pkg/shared/auth"\' has no exported member \'requireAuth\'.\n'
                    'tests/auth.test.ts(2,10): error TS2305: Module \'"../pkg/other/billing"\' has no exported member \'charge\'.\n'
                ),
                default_targets,
            ),
            (
                "ts2305_target_plus_test_file",
                (
                    'tests/auth.test.ts(1,10): error TS2305: Module \'"../pkg/shared/auth"\' has no exported member \'requireAuth\'.\n'
                    'tests/auth.test.ts(2,10): error TS2305: Module \'"./helpers"\' has no exported member \'seed\'.\n'
                ),
                ["pkg/shared/auth.ts", "tests/helpers.ts"],
            ),
            (
                "ts2305_deno_plus_ts2345_deno",
                (
                    'TS2305 [ERROR]: Module \'"file:///workspace/repo/pkg/shared/auth.ts"\' has no exported member \'requireAuth\'.\n'
                    "TS2345 [ERROR]: Argument of type 'string' is not assignable to parameter of type 'number'.\n"
                ),
                default_targets,
            ),
            (
                "standalone_ts2345_deno_with_targets",
                (
                    "TS2345 [ERROR]: Argument of type 'string' is not assignable to parameter of type 'number'.\n"
                    "expect(received).toBe(1)\n"
                ),
                default_targets,
            ),
            (
                "standalone_ts2345_deno_no_targets",
                (
                    "TS2345 [ERROR]: Argument of type 'string' is not assignable to parameter of type 'number'.\n"
                    "expect(received).toBe(1)\n"
                ),
                None,
            ),
            (
                "ts2305_target_plus_ts2322_tsc",
                (
                    'tests/auth.test.ts(1,10): error TS2305: Module \'"../pkg/shared/auth"\' has no exported member \'requireAuth\'.\n'
                    "tests/auth.test.ts(4,3): error TS2322: Type 'string' is not assignable to type 'number'.\n"
                ),
                default_targets,
            ),
            (
                "ts2305_target_plus_unparseable_ts2305",
                (
                    'TS2305 [ERROR]: Module \'"file:///workspace/repo/pkg/shared/auth.ts"\' has no exported member \'requireAuth\'.\n'
                    "TS2305 [ERROR]: Unparseable diagnostic without quoted module\n"
                ),
                default_targets,
            ),
            (
                "esm_plus_parse_err",
                (
                    "SyntaxError: The requested module './auth.ts' does not provide an export named 'requireAuth'\n"
                    "SyntaxError: Unexpected token '}'\n"
                ),
                default_targets,
            ),
            (
                "esm_target_plus_non_target",
                (
                    "SyntaxError: The requested module './auth.ts' does not provide an export named 'requireAuth'\n"
                    "SyntaxError: The requested module './unrelated.ts' does not provide an export named 'other'\n"
                ),
                default_targets,
            ),
        ]
        for label, output, targets in cases:
            with self.subTest(case=label):
                ok, _ = supervisor.parse_test_failure_markers(
                    output,
                    expected_targets=targets,
                    work_dir=repo_root,
                )
                self.assertFalse(ok)

    def test_target_scoped_esm_missing_export_markers(self) -> None:
        repo_root = Path("/workspace/repo")
        accepted_cases = [
            (
                "esm_relative_single_quoted",
                "SyntaxError: The requested module './auth.ts' does not provide an export named 'requireAuth'",
                ["pkg/shared/auth.ts"],
            ),
            (
                "esm_file_uri_double_quoted",
                'SyntaxError: The requested module "file:///workspace/repo/pkg/shared/auth.ts" does not provide an export named "requireAuth"',
                ["pkg/shared/auth.ts"],
            ),
            (
                "esm_multiple_targets",
                (
                    "SyntaxError: The requested module './auth.ts' does not provide an export named 'requireAuth'\n"
                    'SyntaxError: The requested module "file:///workspace/repo/pkg/shared/tokens.ts" does not provide an export named "mintToken"\n'
                ),
                ["pkg/shared/auth.ts", "pkg/shared/tokens.ts"],
            ),
        ]
        for label, output, targets in accepted_cases:
            with self.subTest(case=label):
                ok, _ = supervisor.parse_test_failure_markers(
                    output,
                    expected_targets=targets,
                    work_dir=repo_root,
                )
                self.assertTrue(ok)

        with self.subTest(case="esm_missing_export_no_targets"):
            ok, _ = supervisor.parse_test_failure_markers(
                "SyntaxError: The requested module './auth.ts' does not provide an export named 'requireAuth'",
                expected_targets=None,
                work_dir=repo_root,
            )
            self.assertFalse(ok)

    def test_normalize_module_token_and_expected_target_uri_stripping(self) -> None:
        with self.subTest(case="nested_quotes_and_file_uri"):
            result = supervisor._normalize_module_token(
                '"file:///workspace/repo/pkg/shared/auth.ts"',
                (".ts",),
            )
            self.assertEqual(result, ("workspace.repo.pkg.shared.auth", "auth"))

        with self.subTest(case="percent_decoded_file_uri"):
            result = supervisor._normalize_module_token(
                "file:///workspace/my%20repo/pkg/auth%20helper.ts",
                (".ts",),
            )
            self.assertEqual(result, ("workspace.my repo.pkg.auth helper", "auth helper"))

        work_dir_cases = [
            (
                "work_dir_file_uri",
                "file:///workspace/repo/pkg/shared/auth.ts",
                Path("/workspace/repo"),
                ("pkg.shared.auth", "auth"),
            ),
            (
                "work_dir_absolute_path",
                "/workspace/repo/pkg/shared/auth.ts",
                Path("/workspace/repo"),
                ("pkg.shared.auth", "auth"),
            ),
            (
                "work_dir_quoted_percent_encoded",
                '"file:///workspace/my%20repo/pkg/shared/auth.ts"',
                Path("/workspace/my repo"),
                ("pkg.shared.auth", "auth"),
            ),
        ]
        for label, raw, root_path, expected in work_dir_cases:
            with self.subTest(case=label):
                try:
                    result = supervisor._normalize_module_token(
                        raw,
                        (".ts",),
                        work_dir=root_path,
                    )
                except TypeError as exc:
                    self.fail(f"work_dir kwarg unsupported: {exc}")
                self.assertEqual(result, expected)

        with tempfile.TemporaryDirectory() as tmpdir:
            repo_root = Path(tmpdir) / "test" / "repo"
            repo_root.mkdir(parents=True)

            with self.subTest(case="test_named_ancestor_stripped"):
                matched = supervisor._is_expected_red_target_module(
                    f'"file://{repo_root}/pkg/shared/auth.ts"',
                    ["pkg/shared/auth.ts"],
                    work_dir=repo_root,
                    path_rules=PathRules(),
                )
                self.assertTrue(matched)

            with self.subTest(case="url_encoded_target_path"):
                spaced_root = Path(tmpdir) / "my repo"
                spaced_root.mkdir(parents=True)
                uri = f"file://{quote(str(spaced_root))}/pkg/auth%20helper.ts"
                matched = supervisor._is_expected_red_target_module(
                    uri,
                    ["pkg/auth helper.ts"],
                    work_dir=spaced_root,
                    path_rules=PathRules(),
                )
                self.assertTrue(matched)

            with self.subTest(case="empty_targets_package_root_fallback"):
                (repo_root / "pkg").mkdir(parents=True)
                rules = PathRules(code_prefixes=("pkg/",))
                matched = supervisor._is_expected_red_target_module(
                    f"file://{repo_root}/pkg/auth.ts",
                    [],
                    work_dir=repo_root,
                    path_rules=rules,
                )
                self.assertTrue(matched)

            with self.subTest(case="test_file_exclusion_preserved"):
                matched = supervisor._is_expected_red_target_module(
                    f"file://{repo_root}/tests/auth.test.ts",
                    ["pkg/shared/auth.ts"],
                    work_dir=repo_root,
                    path_rules=PathRules(),
                )
                self.assertFalse(matched)

    def test_deno_durations_jest_crash_guard_and_runtime_type_error(self) -> None:
        accepted_cases: list[tuple[str, str, list[str] | None]] = [
            ("deno_micro_sign", "test_auth ... FAILED (473\u00b5s)", None),
            ("deno_greek_mu", "test_auth ... FAILED (473\u03bcs)", None),
            ("deno_ascii_us", "test_auth ... FAILED (473us)", None),
            ("deno_lt_1ms", "test_auth ... FAILED (<1ms)", None),
            ("deno_ms", "test_auth ... FAILED (12ms)", None),
            ("deno_sec_decimal", "test_auth ... FAILED (1.2s)", None),
            ("deno_min_sec", "test_auth ... FAILED (1m2s)", None),
            (
                "jest_bullet_thrown",
                'FAIL src/auth.test.ts\n  \u25cf auth guard \u203a rejects missing token\n    thrown: "unauthorized"\n',
                None,
            ),
            (
                "jest_summary_failed",
                "FAIL src/auth.test.ts\nTest Suites: 1 failed, 1 total\nTests:       1 failed, 2 passed, 3 total\n",
                None,
            ),
            (
                "jest_crash_target_missing",
                "FAIL src/auth.test.ts\n  \u25cf Test suite failed to run\n\n    Cannot find module '@/pkg/auth' from 'src/auth.test.ts'\n",
                ["pkg/auth.ts"],
            ),
            ("runtime_type_error_direct", "TypeError: requireAuth is not a function\n", None),
            (
                "runtime_type_error_transpiled",
                "TypeError: (0 , auth_1.requireAuth) is not a function\n",
                None,
            ),
        ]
        for label, output, targets in accepted_cases:
            with self.subTest(case=label):
                ok, _ = supervisor.parse_test_failure_markers(
                    output,
                    expected_targets=targets,
                )
                self.assertTrue(ok)

        rejected_cases = [
            (
                "jest_crash_bare",
                "FAIL src/auth.test.ts\n  \u25cf Test suite failed to run\n\n    Jest encountered an unexpected token\n",
            ),
            (
                "jest_crash_type_error",
                "FAIL src/auth.test.ts\n  \u25cf Test suite failed to run\n\n    TypeError: (0 , auth.requireAuth) is not a function\n",
            ),
            (
                "jest_crash_incidental_expect",
                "FAIL src/auth.test.ts\n  \u25cf Test suite failed to run\n\n    expect(x).toBe(1)\n",
            ),
            ("jest_bare_fail_path", "FAIL src/auth.test.ts\n"),
            (
                "unittest_error_type_error",
                "ERROR: test_x (tests.test_mod.TestMod)\nTypeError: fn is not a function\n",
            ),
        ]
        for label, output in rejected_cases:
            with self.subTest(case=label):
                ok, _ = supervisor.parse_test_failure_markers(output)
                self.assertFalse(ok)

    def test_ansi_colored_deno_and_tsc_pretty_diagnostics(self) -> None:
        repo_root = Path("/workspace/repo")
        targets = ["pkg/shared/auth.ts"]
        accepted_cases: list[tuple[str, str, list[str] | None]] = [
            (
                "deno_ansi_ts2305",
                '\x1b[0m\x1b[32mCheck\x1b[0m auth.test.ts\n'
                '\x1b[0m\x1b[1mTS2305 \x1b[0m[ERROR]: Module \'"file:///workspace/repo/pkg/shared/auth.ts"\' has no exported member \'requireAuth\'.\n',
                targets,
            ),
            (
                "deno_ansi_ts2724",
                '\x1b[0m\x1b[1mTS2724 \x1b[0m[ERROR]: \'"file:///workspace/repo/pkg/shared/auth.ts"\' has no exported member named \'verifyAut\'. Did you mean \'verifyAuth\'?\n',
                targets,
            ),
            (
                "deno_ansi_failed_duration",
                "test_auth ... \x1b[0m\x1b[31mFAILED\x1b[0m \x1b[0m\x1b[38;5;245m(647\u00b5s)\x1b[0m\n",
                None,
            ),
            (
                "deno_ansi_failed_summary",
                "\x1b[0m\x1b[31mFAILED\x1b[0m | 0 passed | 1 failed \x1b[0m\x1b[38;5;245m(7ms)\x1b[0m\n",
                None,
            ),
            (
                "tsc_pretty_ansi_ts2305",
                "\x1b[96mtests/auth.test.ts\x1b[0m:\x1b[93m1\x1b[0m:\x1b[93m10\x1b[0m - "
                "\x1b[91merror\x1b[0m\x1b[90m TS2305: \x1b[0m"
                'Module \'"../pkg/shared/auth"\' has no exported member \'requireAuth\'.\n',
                targets,
            ),
        ]
        for label, output, expected in accepted_cases:
            with self.subTest(case=label):
                ok, _ = supervisor.parse_test_failure_markers(
                    output,
                    expected_targets=expected,
                    work_dir=repo_root,
                )
                self.assertTrue(ok)

        rejected_cases: list[tuple[str, str, list[str] | None]] = [
            (
                "deno_ansi_ts2345_with_echoed_expect",
                "\x1b[0m\x1b[1mTS2345 \x1b[0m[ERROR]: Argument of type 'string' is not assignable to parameter of type 'number'.\n"
                'Deno.test("x", () => { expect(verifyAuth("bad")).toBe(1); });\n',
                targets,
            ),
            (
                "deno_ansi_ts2305_plus_ts2345",
                '\x1b[0m\x1b[1mTS2305 \x1b[0m[ERROR]: Module \'"file:///workspace/repo/pkg/shared/auth.ts"\' has no exported member \'requireAuth\'.\n'
                "\x1b[0m\x1b[1mTS2345 \x1b[0m[ERROR]: Argument of type 'string' is not assignable to parameter of type 'number'.\n",
                targets,
            ),
        ]
        for label, output, expected in rejected_cases:
            with self.subTest(case=label):
                ok, _ = supervisor.parse_test_failure_markers(
                    output,
                    expected_targets=expected,
                    work_dir=repo_root,
                )
                self.assertFalse(ok)

    def test_colocated_index_and_init_relative_imports(self) -> None:
        repo_root = Path("/workspace/repo")
        accepted_cases: list[tuple[str, str, list[str]]] = [
            (
                "esm_colocated_index_ts",
                "SyntaxError: The requested module './index.ts' does not provide an export named 'handler'\n",
                ["pkg/enrich/index.ts"],
            ),
            (
                "tsc_colocated_index",
                'pkg/enrich/index.test.ts(1,10): error TS2305: Module \'"./index"\' has no exported member \'handler\'.\n',
                ["pkg/enrich/index.ts"],
            ),
            (
                "colocated_init_py_target_helper",
                "SyntaxError: The requested module './__init__.py' does not provide an export named 'init'\n",
                ["pkg/enrich/__init__.py"],
            ),
        ]
        for label, output, targets in accepted_cases:
            with self.subTest(case=label):
                ok, _ = supervisor.parse_test_failure_markers(
                    output,
                    expected_targets=targets,
                    work_dir=repo_root,
                )
                self.assertTrue(ok)

        rejected_cases: list[tuple[str, str, list[str]]] = [
            (
                "colocated_index_against_non_index_target",
                "SyntaxError: The requested module './index.ts' does not provide an export named 'handler'\n",
                ["pkg/enrich/auth.ts"],
            ),
            (
                "repo_root_file_uri_index_against_nested_index_target",
                'TS2305 [ERROR]: Module \'"file:///workspace/repo/index.ts"\' has no exported member \'handler\'.\n',
                ["pkg/enrich/index.ts"],
            ),
            (
                "bare_package_index_against_nested_index_target",
                'pkg/enrich/index.test.ts(1,10): error TS2305: Module \'"index"\' has no exported member \'handler\'.\n',
                ["pkg/enrich/index.ts"],
            ),
            (
                "sibling_dir_index_against_nested_index_target",
                "SyntaxError: The requested module '../other/index.ts' does not provide an export named 'handler'\n",
                ["pkg/enrich/index.ts"],
            ),
        ]
        for label, output, targets in rejected_cases:
            with self.subTest(case=label):
                ok, _ = supervisor.parse_test_failure_markers(
                    output,
                    expected_targets=targets,
                    work_dir=repo_root,
                )
                self.assertFalse(ok)


# ---------------------------------------------------------------------------
# 4.4 Red Target Extraction & Production Violation Detection
# ---------------------------------------------------------------------------


class TestRedTargetExtractionAndProductionViolation(unittest.TestCase):
    """Verify `is_red_production_violation` and `extract_expected_red_targets`."""

    def test_is_red_production_violation_uses_path_segments_and_profile(self) -> None:
        default_profile = _make_synthetic_ts_py_profile()

        # Directories merely ending in 'test' are production violations
        self.assertTrue(
            supervisor.is_red_production_violation("app/api/contest/route.ts", profile=default_profile)
        )
        self.assertTrue(
            supervisor.is_red_production_violation("lib/backtest/engine.ts", profile=default_profile)
        )

        # True test paths and metadata paths are allowed
        self.assertFalse(
            supervisor.is_red_production_violation(
                "app/api/__tests__/route.test.ts", profile=default_profile
            )
        )
        self.assertFalse(
            supervisor.is_red_production_violation("tests/test_core.py", profile=default_profile)
        )
        self.assertFalse(
            supervisor.is_red_production_violation(
                "conductor/tracks/t/plan.md", profile=default_profile
            )
        )

        # Custom Rust-style PathRules
        rust_profile = RepoProfile(
            paths=PathRules(
                code_prefixes=("pkg/",),
                code_extensions=(".rs",),
                manifest_files=("Cargo.toml",),
                test_dirs=("specs",),
            )
        )
        self.assertTrue(supervisor.is_red_production_violation("pkg/lib.rs", profile=rust_profile))
        self.assertTrue(supervisor.is_red_production_violation("Cargo.toml", profile=rust_profile))
        self.assertFalse(
            supervisor.is_red_production_violation("specs/lib_spec.rs", profile=rust_profile)
        )
        self.assertFalse(supervisor.is_red_production_violation("README.md", profile=rust_profile))

    def test_extract_expected_red_targets_combines_and_filters_deterministically(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            plan_file = Path(tmpdir) / "phase-6-task-1-plan.md"
            plan_file.write_text(
                (
                    "# Plan\n"
                    "Target module: `conductor_tools.supervisor` and `src/extra_mod.py`.\n"
                    "Avoid stdlib `unittest.mock`, `pytest.mark`, `pathlib.Path`, "
                    "`typing.Optional`, `dataclasses.dataclass`.\n"
                    "Ignore test file `tests/test_models.py` and `tests.test_models` "
                    "and metadata `conductor/tracks/demo/plan.md`.\n"
                ),
                encoding="utf-8",
            )

            task = TaskInfo(
                task_num=1,
                description="Write failing unit tests for `models.py` and `conductor_tools.profile` (TDD Red)",
                status="pending",
                status_char=" ",
                is_checkpoint=False,
                subtasks=(
                    "Create `tests/test_models.py` using `unittest.mock` for `models.py` and `src/helper.ts`",
                    "Reference `conductor/tracks/demo/plan.md` and `conductor_tools.supervisor`",
                ),
            )
            blueprint = TaskBlueprint(
                plan_path=plan_file,
                target_files=("src/blueprint_target.py", "tests/test_models.py", "conductor/profile.toml"),
                referenced_test_files=("tests/test_models.py",),
            )

            targets = supervisor.extract_expected_red_targets(
                task,
                blueprint=blueprint,
                plan_file=plan_file,
                profile=_make_synthetic_ts_py_profile(),
            )

            self.assertIsInstance(targets, tuple)
            # No duplicates
            self.assertEqual(len(targets), len(set(targets)))

            # Included non-test targets
            for expected in (
                "src/blueprint_target.py",
                "models.py",
                "conductor_tools.profile",
                "src/helper.ts",
                "conductor_tools.supervisor",
                "src/extra_mod.py",
            ):
                self.assertIn(expected, targets)

            # Excluded metadata, tests, and stdlib/test-runner modules
            for excluded in (
                "tests/test_models.py",
                "tests.test_models",
                "conductor/tracks/demo/plan.md",
                "conductor/profile.toml",
                "unittest.mock",
                "pytest.mark",
                "pathlib.Path",
                "typing.Optional",
                "dataclasses.dataclass",
            ):
                self.assertNotIn(excluded, targets)


# ---------------------------------------------------------------------------
# 4.5 `verify_red_task`
# ---------------------------------------------------------------------------


class TestVerifyRedTask(unittest.TestCase):
    """Verify dual-check Red gate, ast.parse syntax check, and shared command execution."""

    def test_verify_red_task_passes_on_assertion_or_target_missing_module(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            test_file = root / "tests" / "test_widget.py"
            test_file.parent.mkdir(parents=True)
            test_file.write_text("import unittest\nclass T(unittest.TestCase): pass\n", encoding="utf-8")

            with (
                patch(
                    "conductor_tools.supervisor.subprocess.run",
                    return_value=_completed_proc(1, stdout="FAIL: test_a\nAssertionError: 1 != 2\n"),
                ),
                patch(
                    "conductor_tools.supervisor.get_diff_name_only",
                    return_value=["tests/test_widget.py"],
                ),
            ):
                self.assertTrue(
                    supervisor.verify_red_task(
                        "python3.12 -m unittest tests/test_widget.py",
                        base_sha="abc1234",
                        cwd=root,
                    )
                )

            with (
                patch(
                    "conductor_tools.supervisor.subprocess.run",
                    return_value=_completed_proc(
                        1,
                        stdout=(
                            "ERROR: tests.test_widget (unittest.loader._FailedTest.tests.test_widget)\n"
                            "ModuleNotFoundError: No module named 'pkg.widget'\n"
                        ),
                    ),
                ),
                patch(
                    "conductor_tools.supervisor.get_diff_name_only",
                    return_value=["tests/test_widget.py"],
                ),
            ):
                self.assertTrue(
                    supervisor.verify_red_task(
                        "python3.12 -m unittest tests/test_widget.py",
                        base_sha="abc1234",
                        cwd=root,
                        expected_targets=["widget.py"],
                    )
                )

    def test_verify_red_task_failure_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            valid_test = root / "tests" / "test_ok.py"
            valid_test.parent.mkdir(parents=True)
            valid_test.write_text("x = 1\n", encoding="utf-8")

            # 1. Test unexpectedly passes (exit 0)
            with (
                patch(
                    "conductor_tools.supervisor.subprocess.run",
                    return_value=_completed_proc(0, stdout="OK\n"),
                ),
                patch(
                    "conductor_tools.supervisor.get_diff_name_only",
                    return_value=["tests/test_ok.py"],
                ),
            ):
                with self.assertRaises(SupervisorInvariantError):
                    supervisor.verify_red_task("pytest", base_sha="abc1234", cwd=root)

            # 2. Syntax/load error instead of assertion failure
            with (
                patch(
                    "conductor_tools.supervisor.subprocess.run",
                    return_value=_completed_proc(1, stderr="SyntaxError: bad token\n"),
                ),
                patch(
                    "conductor_tools.supervisor.get_diff_name_only",
                    return_value=["tests/test_ok.py"],
                ),
            ):
                with self.assertRaises(SupervisorInvariantError):
                    supervisor.verify_red_task("pytest", base_sha="abc1234", cwd=root)

            # 3. Production file modified in git diff
            for prod_file in ("src/service.py", "app/api/contest/route.ts"):
                with self.subTest(prod_file=prod_file):
                    with (
                        patch(
                            "conductor_tools.supervisor.subprocess.run",
                            return_value=_completed_proc(1, stdout="FAIL: test_x\nAssertionError\n"),
                        ),
                        patch(
                            "conductor_tools.supervisor.get_diff_name_only",
                            return_value=["tests/test_ok.py", prod_file],
                        ),
                    ):
                        with self.assertRaises(SupervisorInvariantError):
                            supervisor.verify_red_task(
                                "pytest",
                                base_sha="abc1234",
                                cwd=root,
                                profile=_make_synthetic_ts_py_profile(),
                            )

            # 4. Modified .py test file on disk has SyntaxError even if stdout has target-scoped ModuleNotFoundError
            broken_test = root / "tests" / "test_broken.py"
            broken_test.write_text("def broken(:\n    pass\n", encoding="utf-8")
            with (
                patch(
                    "conductor_tools.supervisor.subprocess.run",
                    return_value=_completed_proc(
                        1,
                        stdout=(
                            "ERROR: tests.test_broken (unittest.loader._FailedTest.tests.test_broken)\n"
                            "ModuleNotFoundError: No module named 'pkg.widget'\n"
                        ),
                    ),
                ),
                patch(
                    "conductor_tools.supervisor.get_diff_name_only",
                    return_value=["tests/test_broken.py"],
                ),
            ):
                with self.assertRaises(SupervisorInvariantError):
                    supervisor.verify_red_task(
                        "python3.12 -m unittest tests/test_broken.py",
                        base_sha="abc1234",
                        cwd=root,
                        expected_targets=["widget.py"],
                    )

    def test_verify_red_task_command_parsing_env_cd_isolation_and_error_wrapping(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            pkg_dir = root / "pkg"
            pkg_dir.mkdir()
            calls: list[tuple[list[str], str, dict[str, str] | None]] = []

            def fake_run(argv, **kwargs):
                calls.append((list(argv), str(kwargs.get("cwd")), kwargs.get("env")))
                return _completed_proc(1, stdout="FAIL: test_a\nAssertionError: boom\n")

            with (
                patch("conductor_tools.supervisor.subprocess.run", side_effect=fake_run),
                patch("conductor_tools.supervisor.get_diff_name_only", return_value=["tests/test_a.py"]),
            ):
                supervisor.verify_red_task(
                    'FOO=bar pytest -k "test_a or test_b"',
                    base_sha="abc1234",
                    cwd=root,
                    test_cmds=[
                        'cd pkg && FOO=bar pytest -k "test_a or test_b"',
                        "python3.12 -m unittest tests/test_a.py",
                    ],
                )

            self.assertEqual(len(calls), 2)
            # Entry 1: cd pkg + env FOO=bar + quoted flag preserved
            self.assertEqual(calls[0][0], ["pytest", "-k", "test_a or test_b"])
            self.assertEqual(Path(calls[0][1]).resolve(), pkg_dir.resolve())
            self.assertIsNotNone(calls[0][2])
            self.assertEqual(calls[0][2]["FOO"], "bar")
            # Entry 2: cd pkg did NOT leak into line 2
            self.assertEqual(calls[1][0], ["python3.12", "-m", "unittest", "tests/test_a.py"])
            self.assertEqual(Path(calls[1][1]).resolve(), root.resolve())

            # Wraps OSError (FileNotFoundError) as SupervisorInvariantError
            with (
                patch(
                    "conductor_tools.supervisor.subprocess.run",
                    side_effect=FileNotFoundError("no such binary"),
                ),
                patch("conductor_tools.supervisor.get_diff_name_only", return_value=["tests/test_a.py"]),
            ):
                with self.assertRaises(SupervisorInvariantError):
                    supervisor.verify_red_task("nonexistent_bin", base_sha="abc1234", cwd=root)

            # Wraps ValueError from parse_verification_commands as SupervisorInvariantError
            for bad_cmd in (
                "cd missing_dir && pytest",
                "cd ../outside && pytest",
                "pytest | cat",
                'pytest -k "unclosed',
            ):
                with self.subTest(bad_cmd=bad_cmd):
                    with (
                        patch("conductor_tools.supervisor.subprocess.run") as mock_run,
                        patch(
                            "conductor_tools.supervisor.get_diff_name_only",
                            return_value=["tests/test_a.py"],
                        ),
                    ):
                        with self.assertRaises(SupervisorInvariantError):
                            supervisor.verify_red_task(bad_cmd, base_sha="abc1234", cwd=root)
                        mock_run.assert_not_called()

            # Propagates ProcessExecutionError when git diff fails
            with (
                patch(
                    "conductor_tools.supervisor.subprocess.run",
                    return_value=_completed_proc(1, stdout="FAIL: test_a\nAssertionError\n"),
                ),
                patch(
                    "conductor_tools.supervisor.get_diff_name_only",
                    side_effect=ProcessExecutionError("git diff failed"),
                ),
            ):
                with self.assertRaises(ProcessExecutionError):
                    supervisor.verify_red_task("pytest", base_sha="abc1234", cwd=root)

    def test_verify_red_task_includes_command_and_bounded_combined_excerpt_on_marker_failure(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            test_file = root / "tests" / "test_ok.py"
            test_file.parent.mkdir(parents=True)
            test_file.write_text("x = 1\n", encoding="utf-8")

            with self.subTest(case="combined_stdout_stderr_and_command"):
                with (
                    patch(
                        "conductor_tools.supervisor.subprocess.run",
                        return_value=_completed_proc(
                            1,
                            stdout="STDOUT_FAILURE_DETAIL_LINE\n",
                            stderr="npm warn deprecated pkg@1.0.0\n",
                        ),
                    ),
                    patch(
                        "conductor_tools.supervisor.get_diff_name_only",
                        return_value=["tests/test_ok.py"],
                    ),
                ):
                    with self.assertRaises(SupervisorInvariantError) as ctx:
                        supervisor.verify_red_task(
                            "pytest tests/test_ok.py",
                            base_sha="abc1234",
                            cwd=root,
                        )
                msg = str(ctx.exception)
                self.assertIn(
                    "Red task failed without valid assertion/target failure markers:",
                    msg,
                )
                self.assertIn("pytest tests/test_ok.py", msg)
                self.assertIn("STDOUT_FAILURE_DETAIL_LINE", msg)
                self.assertIn("npm warn deprecated pkg@1.0.0", msg)

            with self.subTest(case="line_bound_40_lines"):
                stdout_lines = "\n".join(f"line-{i:03d}" for i in range(1, 71)) + "\n"
                stderr_lines = "\n".join(f"line-{i:03d}" for i in range(71, 81)) + "\n"
                with (
                    patch(
                        "conductor_tools.supervisor.subprocess.run",
                        return_value=_completed_proc(1, stdout=stdout_lines, stderr=stderr_lines),
                    ),
                    patch(
                        "conductor_tools.supervisor.get_diff_name_only",
                        return_value=["tests/test_ok.py"],
                    ),
                ):
                    with self.assertRaises(SupervisorInvariantError) as ctx:
                        supervisor.verify_red_task(
                            "pytest tests/test_ok.py",
                            base_sha="abc1234",
                            cwd=root,
                        )
                msg = str(ctx.exception)
                self.assertIn("line-080", msg)
                self.assertNotIn("line-001", msg)
                self.assertNotIn("line-040", msg)

            with self.subTest(case="char_bound_2000_chars"):
                long_lines = [
                    "HEAD_SENTINEL " + ("x" * 386),
                    *("m" * 400 for _ in range(8)),
                    ("y" * 386) + " TAIL_SENTINEL",
                ]
                with (
                    patch(
                        "conductor_tools.supervisor.subprocess.run",
                        return_value=_completed_proc(1, stdout="\n".join(long_lines) + "\n"),
                    ),
                    patch(
                        "conductor_tools.supervisor.get_diff_name_only",
                        return_value=["tests/test_ok.py"],
                    ),
                ):
                    with self.assertRaises(SupervisorInvariantError) as ctx:
                        supervisor.verify_red_task(
                            "pytest tests/test_ok.py",
                            base_sha="abc1234",
                            cwd=root,
                        )
                msg = str(ctx.exception)
                self.assertIn("TAIL_SENTINEL", msg)
                self.assertNotIn("HEAD_SENTINEL", msg)
                self.assertLessEqual(len(msg), 2_300)

    def test_verify_red_task_aggregates_test_prod_diff_and_ast_violations_preserving_single_text(
        self,
    ) -> None:
        profile = _make_synthetic_ts_py_profile()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            valid_test = root / "tests" / "test_ok.py"
            valid_test.parent.mkdir(parents=True)
            valid_test.write_text("x = 1\n", encoding="utf-8")
            broken_test = root / "tests" / "test_broken.py"
            broken_test.write_text("def broken(:\n    pass\n", encoding="utf-8")

            with self.subTest(case="invalid_marker_plus_multiple_prod_files"):
                with (
                    patch(
                        "conductor_tools.supervisor.subprocess.run",
                        return_value=_completed_proc(1, stdout="unrecognized runner output\n"),
                    ),
                    patch(
                        "conductor_tools.supervisor.get_diff_name_only",
                        return_value=["tests/test_ok.py", "src/service.py", "lib/helper.ts"],
                    ),
                ):
                    with self.assertRaises(SupervisorInvariantError) as ctx:
                        supervisor.verify_red_task(
                            "pytest",
                            base_sha="abc1234",
                            cwd=root,
                            profile=profile,
                        )
                msg = str(ctx.exception)
                self.assertIn("without valid assertion/target failure markers", msg)
                self.assertIn("src/service.py", msg)
                self.assertIn("lib/helper.ts", msg)

            with self.subTest(case="exit_zero_plus_prod_file_plus_broken_ast"):
                with (
                    patch(
                        "conductor_tools.supervisor.subprocess.run",
                        return_value=_completed_proc(0, stdout="OK\n"),
                    ),
                    patch(
                        "conductor_tools.supervisor.get_diff_name_only",
                        return_value=["tests/test_broken.py", "src/service.py"],
                    ),
                ):
                    with self.assertRaises(SupervisorInvariantError) as ctx:
                        supervisor.verify_red_task(
                            "pytest",
                            base_sha="abc1234",
                            cwd=root,
                            profile=profile,
                        )
                msg = str(ctx.exception)
                self.assertIn("unexpectedly passed", msg)
                self.assertIn("src/service.py", msg)
                self.assertIn("tests/test_broken.py", msg)

            with self.subTest(case="valid_red_failure_plus_multiple_prod_files"):
                with (
                    patch(
                        "conductor_tools.supervisor.subprocess.run",
                        return_value=_completed_proc(1, stdout="FAIL: test_x\nAssertionError: 1 != 2\n"),
                    ),
                    patch(
                        "conductor_tools.supervisor.get_diff_name_only",
                        return_value=["tests/test_ok.py", "src/alpha.py", "src/beta.py"],
                    ),
                ):
                    with self.assertRaises(SupervisorInvariantError) as ctx:
                        supervisor.verify_red_task(
                            "pytest",
                            base_sha="abc1234",
                            cwd=root,
                            profile=profile,
                        )
                msg = str(ctx.exception)
                self.assertIn("src/alpha.py", msg)
                self.assertIn("src/beta.py", msg)

            with self.subTest(case="single_prod_file_exact_message"):
                with (
                    patch(
                        "conductor_tools.supervisor.subprocess.run",
                        return_value=_completed_proc(1, stdout="FAIL: test_x\nAssertionError: 1 != 2\n"),
                    ),
                    patch(
                        "conductor_tools.supervisor.get_diff_name_only",
                        return_value=["tests/test_ok.py", "src/service.py"],
                    ),
                ):
                    with self.assertRaises(SupervisorInvariantError) as ctx:
                        supervisor.verify_red_task(
                            "pytest",
                            base_sha="abc1234",
                            cwd=root,
                            profile=profile,
                        )
                self.assertEqual(
                    str(ctx.exception),
                    "Red task modified production code: src/service.py",
                )

            with self.subTest(case="single_exit_zero_exact_message"):
                with (
                    patch(
                        "conductor_tools.supervisor.subprocess.run",
                        return_value=_completed_proc(0, stdout="OK\n"),
                    ),
                    patch(
                        "conductor_tools.supervisor.get_diff_name_only",
                        return_value=["tests/test_ok.py"],
                    ),
                ):
                    with self.assertRaises(SupervisorInvariantError) as ctx:
                        supervisor.verify_red_task(
                            "pytest",
                            base_sha="abc1234",
                            cwd=root,
                            profile=profile,
                        )
                self.assertEqual(
                    str(ctx.exception),
                    "Red task test unexpectedly passed (exit code 0): pytest",
                )

            with self.subTest(case="single_ast_error_exact_prefix"):
                with (
                    patch(
                        "conductor_tools.supervisor.subprocess.run",
                        return_value=_completed_proc(1, stdout="FAIL: test_x\nAssertionError: 1 != 2\n"),
                    ),
                    patch(
                        "conductor_tools.supervisor.get_diff_name_only",
                        return_value=["tests/test_broken.py"],
                    ),
                ):
                    with self.assertRaises(SupervisorInvariantError) as ctx:
                        supervisor.verify_red_task(
                            "pytest",
                            base_sha="abc1234",
                            cwd=root,
                            profile=profile,
                        )
                self.assertTrue(
                    str(ctx.exception).startswith(
                        "Red task modified Python test with syntax error (tests/test_broken.py): "
                    )
                )


# ---------------------------------------------------------------------------
# 4.6 `verify_green_task`
# ---------------------------------------------------------------------------


class TestVerifyGreenTask(unittest.TestCase):
    """Verify Green-phase execution, `RepoProfile.type_check.cmd` handling, and safe command parsing."""

    def test_verify_green_task_pass_and_failure_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            profile = RepoProfile(type_check=TypeCheckProfile(cmd="mypy src"))

            with patch(
                "conductor_tools.supervisor.subprocess.run",
                return_value=_completed_proc(0, stdout="ok\n"),
            ) as mock_run:
                self.assertTrue(supervisor.verify_green_task("pytest", cwd=root, profile=profile))
                self.assertEqual(mock_run.call_count, 2)

            # Test command failure raises SupervisorInvariantError with captured failure detail
            with patch(
                "conductor_tools.supervisor.subprocess.run",
                return_value=_completed_proc(1, stderr="AssertionError: expected 2 == 3\n"),
            ):
                with self.assertRaises(SupervisorInvariantError) as ctx:
                    supervisor.verify_green_task("pytest", cwd=root, profile=profile)
                self.assertIn("AssertionError: expected 2 == 3", str(ctx.exception))

            # Type-check failure raises SupervisorInvariantError with captured stdout fallback
            with patch(
                "conductor_tools.supervisor.subprocess.run",
                side_effect=[
                    _completed_proc(0, stdout="tests ok\n"),
                    _completed_proc(1, stdout="src/a.py:4: error: Incompatible types\n"),
                ],
            ):
                with self.assertRaises(SupervisorInvariantError) as ctx:
                    supervisor.verify_green_task("pytest", cwd=root, profile=profile)
                self.assertIn("src/a.py:4: error: Incompatible types", str(ctx.exception))

    def test_verify_green_task_type_check_default_vs_explicit_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)

            # Generic default RepoProfile() has type_check.cmd=None -> only test_cmd runs
            with patch(
                "conductor_tools.supervisor.subprocess.run",
                return_value=_completed_proc(0),
            ) as mock_run:
                supervisor.verify_green_task("pytest", cwd=root, profile=RepoProfile())
                self.assertEqual(mock_run.call_count, 1)
                self.assertEqual(mock_run.call_args.args[0], ["pytest"])

            # Profile with type_check.cmd runs both when type_check_cmd omitted
            mypy_profile = RepoProfile(type_check=TypeCheckProfile(cmd="mypy src"))
            with patch(
                "conductor_tools.supervisor.subprocess.run",
                return_value=_completed_proc(0),
            ) as mock_run:
                supervisor.verify_green_task("pytest", cwd=root, profile=mypy_profile)
                self.assertEqual(mock_run.call_count, 2)
                self.assertEqual(mock_run.call_args_list[0].args[0], ["pytest"])
                self.assertEqual(mock_run.call_args_list[1].args[0], ["mypy", "src"])

            # Explicit type_check_cmd=None skips mypy even when profile configures it
            with patch(
                "conductor_tools.supervisor.subprocess.run",
                return_value=_completed_proc(0),
            ) as mock_run:
                supervisor.verify_green_task(
                    "pytest",
                    cwd=root,
                    type_check_cmd=None,
                    profile=mypy_profile,
                )
                self.assertEqual(mock_run.call_count, 1)
                self.assertEqual(mock_run.call_args.args[0], ["pytest"])

    def test_verify_green_task_env_cd_and_error_wrapping(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            subdir = root / "pkg"
            subdir.mkdir()
            calls: list[tuple[list[str], str, dict[str, str] | None]] = []

            def fake_run(argv, **kwargs):
                calls.append((list(argv), str(kwargs.get("cwd")), kwargs.get("env")))
                return _completed_proc(0)

            with patch("conductor_tools.supervisor.subprocess.run", side_effect=fake_run):
                supervisor.verify_green_task(
                    'cd pkg && PYTHONPATH=pkg python3.12 -c "x = \'a && b\'; print(x)"',
                    cwd=root,
                    type_check_cmd=None,
                )

            self.assertEqual(len(calls), 1)
            self.assertEqual(
                calls[0][0],
                ["python3.12", "-c", "x = 'a && b'; print(x)"],
            )
            self.assertEqual(Path(calls[0][1]).resolve(), subdir.resolve())
            self.assertIsNotNone(calls[0][2])
            self.assertEqual(calls[0][2]["PYTHONPATH"], "pkg")

            # Wraps FileNotFoundError (OSError)
            with patch(
                "conductor_tools.supervisor.subprocess.run",
                side_effect=FileNotFoundError("missing exe"),
            ):
                with self.assertRaises(SupervisorInvariantError):
                    supervisor.verify_green_task("missing_exe", cwd=root, type_check_cmd=None)

            # Wraps parse_verification_commands ValueErrors without invoking subprocess.run
            invalid_cmds = [
                "cd nonexistent && pytest",
                "cd ../escape && pytest",
                "pytest\necho hi",
                "pytest\recho hi",
                "VAR=val",
                "pytest | tee log.txt",
                'pytest -k "unclosed',
            ]
            for bad_cmd in invalid_cmds:
                with self.subTest(bad_cmd=repr(bad_cmd)):
                    with patch("conductor_tools.supervisor.subprocess.run") as mock_run:
                        with self.assertRaises(SupervisorInvariantError):
                            supervisor.verify_green_task(bad_cmd, cwd=root, type_check_cmd=None)
                        mock_run.assert_not_called()

    def test_verify_green_task_preserves_stdout_with_stderr_warnings_and_bounds_excerpt(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)

            with self.subTest(case="combined_stdout_and_stderr_warnings"):
                with patch(
                    "conductor_tools.supervisor.subprocess.run",
                    return_value=_completed_proc(
                        1,
                        stdout="FAIL src/widget.test.ts\nAssertionError: expected 401 got 200\n",
                        stderr="npm warn exec The following package was not found\n",
                    ),
                ):
                    with self.assertRaises(SupervisorInvariantError) as ctx:
                        supervisor.verify_green_task("pytest", cwd=root, type_check_cmd=None)
                msg = str(ctx.exception)
                self.assertIn("AssertionError: expected 401 got 200", msg)
                self.assertIn("npm warn exec", msg)

            with self.subTest(case="line_bound_40_lines"):
                stdout_lines = "\n".join(f"green-line-{i:03d}" for i in range(1, 81)) + "\n"
                with patch(
                    "conductor_tools.supervisor.subprocess.run",
                    return_value=_completed_proc(
                        1,
                        stdout=stdout_lines,
                        stderr="npm warn trailing warning\n",
                    ),
                ):
                    with self.assertRaises(SupervisorInvariantError) as ctx:
                        supervisor.verify_green_task("pytest", cwd=root, type_check_cmd=None)
                msg = str(ctx.exception)
                self.assertIn("green-line-080", msg)
                self.assertNotIn("green-line-001", msg)
                self.assertNotIn("green-line-035", msg)

            with self.subTest(case="char_bound_2000_chars"):
                long_lines = [
                    "GREEN_HEAD " + ("a" * 389),
                    *("b" * 400 for _ in range(8)),
                    ("c" * 389) + " GREEN_TAIL",
                ]
                with patch(
                    "conductor_tools.supervisor.subprocess.run",
                    return_value=_completed_proc(1, stdout="\n".join(long_lines) + "\n"),
                ):
                    with self.assertRaises(SupervisorInvariantError) as ctx:
                        supervisor.verify_green_task("pytest", cwd=root, type_check_cmd=None)
                msg = str(ctx.exception)
                self.assertIn("GREEN_TAIL", msg)
                self.assertNotIn("GREEN_HEAD", msg)
                self.assertLessEqual(len(msg), 2_300)


# ---------------------------------------------------------------------------
# 4.7 `verify_exempt_task`
# ---------------------------------------------------------------------------


class TestVerifyExemptTask(unittest.TestCase):
    """Verify profile-driven exempt category verification and fail-fast undeclared checks."""

    def test_profile_driven_exempt_commands_and_error_handling(self) -> None:
        profile = _make_synthetic_ts_py_profile()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)

            for category, expected_argv in [
                ("ui", ["npm", "run", "build"]),
                ("infra", ["npm", "run", "lint"]),
                ("types", ["npm", "run", "type-check"]),
            ]:
                with self.subTest(category=category):
                    with patch(
                        "conductor_tools.supervisor.subprocess.run",
                        return_value=_completed_proc(0),
                    ) as mock_run:
                        self.assertTrue(
                            supervisor.verify_exempt_task(category, cwd=root, profile=profile)
                        )
                        mock_run.assert_called_once()
                        self.assertEqual(mock_run.call_args.args[0], expected_argv)

            # Non-zero exit raises SupervisorInvariantError
            with patch(
                "conductor_tools.supervisor.subprocess.run",
                return_value=_completed_proc(1, stderr="build failed"),
            ):
                with self.assertRaises(SupervisorInvariantError):
                    supervisor.verify_exempt_task("ui", cwd=root, profile=profile)

            # OSError wrapped in SupervisorInvariantError
            with patch(
                "conductor_tools.supervisor.subprocess.run",
                side_effect=FileNotFoundError("npm not found"),
            ):
                with self.assertRaises(SupervisorInvariantError):
                    supervisor.verify_exempt_task("ui", cwd=root, profile=profile)

            # Invalid command syntax in exempt rule raises SupervisorInvariantError
            bad_profile = RepoProfile(
                exempt={"broken": ExemptRule(commands=("npm run build | cat",))}
            )
            with patch("conductor_tools.supervisor.subprocess.run") as mock_run:
                with self.assertRaises(SupervisorInvariantError):
                    supervisor.verify_exempt_task("broken", cwd=root, profile=bad_profile)
                mock_run.assert_not_called()

    def test_generic_default_profile_empty_commands_pass_without_subprocess(self) -> None:
        default_profile = RepoProfile()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            for category in ("infra", "scripts"):
                with self.subTest(category=category):
                    with patch("conductor_tools.supervisor.subprocess.run") as mock_run:
                        self.assertTrue(
                            supervisor.verify_exempt_task(category, cwd=root, profile=default_profile)
                        )
                        mock_run.assert_not_called()

    def test_profile_driven_diff_checks_for_docs_exempt(self) -> None:
        default_profile = RepoProfile()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            doc_file = root / "docs" / "guide.md"
            doc_file.parent.mkdir(parents=True)
            doc_file.write_text("# Guide\nContent.\n", encoding="utf-8")

            # Valid non-empty markdown diff passes
            with patch(
                "conductor_tools.supervisor.get_diff_name_only",
                return_value=["docs/guide.md"],
            ):
                self.assertTrue(
                    supervisor.verify_exempt_task(
                        "docs", base_sha="abc1234", cwd=root, profile=default_profile
                    )
                )

            # Empty diff fails when require_non_empty_diff=True
            with patch("conductor_tools.supervisor.get_diff_name_only", return_value=[]):
                with self.assertRaises(SupervisorInvariantError):
                    supervisor.verify_exempt_task(
                        "docs", base_sha="abc1234", cwd=root, profile=default_profile
                    )

            # Non-markdown file in diff fails
            with patch(
                "conductor_tools.supervisor.get_diff_name_only",
                return_value=["docs/guide.md", "src/helper.py"],
            ):
                with self.assertRaises(SupervisorInvariantError):
                    supervisor.verify_exempt_task(
                        "docs", base_sha="abc1234", cwd=root, profile=default_profile
                    )

            # Missing markdown file on disk fails
            with patch(
                "conductor_tools.supervisor.get_diff_name_only",
                return_value=["docs/missing.md"],
            ):
                with self.assertRaises(SupervisorInvariantError):
                    supervisor.verify_exempt_task(
                        "docs", base_sha="abc1234", cwd=root, profile=default_profile
                    )

            # 0-byte and whitespace-only markdown files fail
            for label, content in [("empty", ""), ("whitespace", "   \n\t\n")]:
                with self.subTest(case=label):
                    doc_file.write_text(content, encoding="utf-8")
                    with patch(
                        "conductor_tools.supervisor.get_diff_name_only",
                        return_value=["docs/guide.md"],
                    ):
                        with self.assertRaises(SupervisorInvariantError):
                            supervisor.verify_exempt_task(
                                "docs", base_sha="abc1234", cwd=root, profile=default_profile
                            )

    def test_undeclared_exempt_category_fails_fast(self) -> None:
        default_profile = RepoProfile()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            for undeclared in ("unknown", "ui"):
                with self.subTest(category=undeclared):
                    with self.assertRaises(SupervisorInvariantError):
                        supervisor.verify_exempt_task(undeclared, cwd=root, profile=default_profile)


# ---------------------------------------------------------------------------
# 4.8 `verify_task_execution` & `resolve_target_verification_commands`
# ---------------------------------------------------------------------------


class TestVerifyTaskExecutionAndCommandResolution(unittest.TestCase):
    """Verify in-process command resolution, routing, filtering, and zero-subprocess purity."""

    def test_no_importlib_or_generate_prompt_coupling(self) -> None:
        self.assertFalse(hasattr(supervisor, "_load_generate_prompt_module"))

    def test_missing_phase_or_task_raises_supervisor_invariant_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            track_dir = root / "conductor" / "tracks" / "demo"
            track_dir.mkdir(parents=True)
            (track_dir / "plan.md").write_text(
                "# Plan\n\n## Phase 1: Init\n- [ ] Task: First task\n",
                encoding="utf-8",
            )

            with self.assertRaises(SupervisorInvariantError):
                supervisor.verify_task_execution("demo", phase_num=9, task_num=1, cwd=root)

            with self.assertRaises(SupervisorInvariantError):
                supervisor.verify_task_execution("demo", phase_num=1, task_num=5, cwd=root)

    def test_exempt_routing_and_undeclared_fail_fast(self) -> None:
        profile = _make_synthetic_ts_py_profile()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            track_dir = root / "conductor" / "tracks" / "demo"
            track_dir.mkdir(parents=True)
            (track_dir / "plan.md").write_text(
                (
                    "# Plan\n\n"
                    "## Phase 1: Docs & UI\n"
                    "- [ ] Task: Update guide [exempt: docs]\n"
                    "- [ ] Task: Restyle header [exempt: ui]\n"
                    "- [ ] Task: Unknown task [exempt: bogus]\n"
                ),
                encoding="utf-8",
            )

            with patch(
                "conductor_tools.supervisor.verify_exempt_task", return_value=True
            ) as mock_exempt:
                self.assertTrue(
                    supervisor.verify_task_execution(
                        "demo", 1, 1, base_sha="abc1234", cwd=root, profile=profile
                    )
                )
                mock_exempt.assert_called_once()
                self.assertEqual(mock_exempt.call_args.args[0], "docs")

            with patch(
                "conductor_tools.supervisor.verify_exempt_task", return_value=True
            ) as mock_exempt:
                self.assertTrue(
                    supervisor.verify_task_execution(
                        "demo", 1, 2, base_sha="abc1234", cwd=root, profile=profile
                    )
                )
                mock_exempt.assert_called_once()
                self.assertEqual(mock_exempt.call_args.args[0], "ui")

            with self.assertRaises(SupervisorInvariantError):
                supervisor.verify_task_execution(
                    "demo", 1, 3, base_sha="abc1234", cwd=root, profile=profile
                )

    def test_red_routing_static_analysis_stripping_expected_targets_and_cd_isolation(self) -> None:
        profile = _make_synthetic_ts_py_profile()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            pkg_dir = root / "pkg"
            pkg_dir.mkdir()
            track_dir = root / "conductor" / "tracks" / "demo"
            track_dir.mkdir(parents=True)
            (track_dir / "plan.md").write_text(
                (
                    "# Plan\n\n"
                    "## Phase 1: Red Tasks\n"
                    "- [ ] Task: Write failing unit tests for `models.py` and `profile.py`\n"
                    "- [ ] Task: test(core): add failing checks for `widget.ts`\n"
                    "- [ ] Task: Verify edge cases (TDD Red phase)\n"
                ),
                encoding="utf-8",
            )
            _write_valid_blueprint(
                track_dir / "phase-1-task-1-plan.md",
                target_paths=("pkg/models.py", "pkg/profile.py"),
                commands=(
                    "NODE_ENV=test npm run lint && cd pkg && npm run test:functions",
                    "python3.12 -m pytest tests/test_models.py",
                ),
            )

            # Task 1: verify stripped static-analysis, forwarded expected_targets, and cd isolation
            calls: list[tuple[list[str], str]] = []

            def fake_run(argv, **kwargs):
                # In-process purity: never invoke generate-prompt.py
                self.assertFalse(any("generate-prompt.py" in str(a) for a in argv))
                calls.append((list(argv), str(kwargs.get("cwd"))))
                return _completed_proc(
                    1,
                    stdout=(
                        "ERROR: tests.test_models (unittest.loader._FailedTest.tests.test_models)\n"
                        "ModuleNotFoundError: No module named 'pkg.models'\n"
                    ),
                )

            with (
                patch("conductor_tools.supervisor.subprocess.run", side_effect=fake_run),
                patch(
                    "conductor_tools.supervisor.get_diff_name_only",
                    return_value=["tests/test_models.py"],
                ),
            ):
                self.assertTrue(
                    supervisor.verify_task_execution(
                        "demo", 1, 1, base_sha="abc1234", cwd=root, profile=profile
                    )
                )

            # Both non-static-analysis commands ran; npm run lint was stripped; cd pkg did not leak
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0][0], ["npm", "run", "test:functions"])
            self.assertEqual(Path(calls[0][1]).resolve(), pkg_dir.resolve())
            self.assertEqual(calls[1][0], ["python3.12", "-m", "pytest", "tests/test_models.py"])
            self.assertEqual(Path(calls[1][1]).resolve(), root.resolve())

            # Tasks 2 and 3 also route to verify_red_task
            for task_num in (2, 3):
                with self.subTest(task_num=task_num):
                    with patch(
                        "conductor_tools.supervisor.verify_red_task", return_value=True
                    ) as mock_red:
                        self.assertTrue(
                            supervisor.verify_task_execution(
                                "demo", 1, task_num, base_sha="abc1234", cwd=root, profile=profile
                            )
                        )
                        mock_red.assert_called_once()

    def test_green_routing_type_check_filtering_python_only_skip_and_cd_isolation(self) -> None:
        profile = _make_synthetic_ts_py_profile()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            pkg_dir = root / "pkg"
            pkg_dir.mkdir()
            track_dir = root / "conductor" / "tracks" / "demo"
            track_dir.mkdir(parents=True)
            (track_dir / "plan.md").write_text(
                (
                    "# Plan\n\n"
                    "## Phase 1: Green Tasks\n"
                    "- [ ] Task: Implement `pkg/runner.py` (TDD Green phase)\n"
                    "- [ ] Task: Implement `src/widget.ts` (TDD Green phase)\n"
                    "- [ ] Task: Implement fallback task\n"
                ),
                encoding="utf-8",
            )
            # Task 1: Python-only with cd isolation + type-check segment filtering + arg preserving "type-check"
            _write_valid_blueprint(
                track_dir / "phase-1-task-1-plan.md",
                target_paths=("pkg/runner.py",),
                commands=(
                    "npm run type-check && cd pkg && python3.12 -m unittest",
                    'python3.12 -m py_compile pkg/runner.py && pytest -k "type-check"',
                ),
            )
            # Task 2: TypeScript task should forward profile.type_check.cmd
            _write_valid_blueprint(
                track_dir / "phase-1-task-2-plan.md",
                target_paths=("src/widget.ts",),
                commands=("npm test -- src/widget.test.ts",),
            )

            # Task 1: Python-only skips type_check_cmd, strips `npm run type-check`, keeps `pytest -k "type-check"`, isolates cd
            calls: list[tuple[list[str], str]] = []

            def fake_run(argv, **kwargs):
                self.assertFalse(any("generate-prompt.py" in str(a) for a in argv))
                calls.append((list(argv), str(kwargs.get("cwd"))))
                return _completed_proc(0, stdout="ok\n")

            with patch("conductor_tools.supervisor.subprocess.run", side_effect=fake_run):
                self.assertTrue(
                    supervisor.verify_task_execution(
                        "demo", 1, 1, base_sha="abc1234", cwd=root, profile=profile
                    )
                )

            self.assertEqual(
                calls,
                [
                    (["python3.12", "-m", "unittest"], str(pkg_dir.resolve())),
                    (["python3.12", "-m", "py_compile", "pkg/runner.py"], str(root.resolve())),
                    (["pytest", "-k", "type-check"], str(root.resolve())),
                ],
            )

            # Task 2: TypeScript task runs test command + profile.type_check.cmd
            ts_calls: list[list[str]] = []
            with patch(
                "conductor_tools.supervisor.subprocess.run",
                side_effect=lambda argv, **kwargs: (ts_calls.append(list(argv)), _completed_proc(0))[1],
            ):
                self.assertTrue(
                    supervisor.verify_task_execution(
                        "demo", 1, 2, base_sha="abc1234", cwd=root, profile=profile
                    )
                )
            self.assertEqual(
                ts_calls,
                [
                    ["npm", "test", "--", "src/widget.test.ts"],
                    ["npm", "run", "type-check"],
                ],
            )

            # Task 3: Synthetic repo without conductor/profile.toml loads generic RepoProfile() & falls back to default_test_cmd ("pytest")
            fallback_calls: list[list[str]] = []
            with patch(
                "conductor_tools.supervisor.subprocess.run",
                side_effect=lambda argv, **kwargs: (
                    fallback_calls.append(list(argv)),
                    _completed_proc(0),
                )[1],
            ):
                self.assertTrue(
                    supervisor.verify_task_execution(
                        "demo", 1, 3, base_sha="abc1234", cwd=root
                    )
                )
            self.assertEqual(fallback_calls, [["pytest"]])

    def test_green_type_check_extension_gating_inline_comments_and_checkpoint_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            track_dir = root / "conductor" / "tracks" / "demo"
            track_dir.mkdir(parents=True)
            (track_dir / "plan.md").write_text(
                (
                    "# Plan\n\n"
                    "## Phase 1: Polyglot & Python Type-Check\n"
                    "- [ ] Task: Implement `pkg/runner.py` (TDD Green phase)\n"
                    "- [ ] Task: Implement `db/001.sql` migration (TDD Green phase)\n"
                    "- [ ] Task: Conductor - User Manual Verification 'Phase 1' (Protocol in workflow.md)\n"
                ),
                encoding="utf-8",
            )
            # Task 1: Two independent commands where the first ends with an inline `# comment`
            _write_valid_blueprint(
                track_dir / "phase-1-task-1-plan.md",
                target_paths=("pkg/runner.py",),
                commands=(
                    "pytest tests/test_a.py # check a",
                    "pytest tests/test_b.py",
                ),
            )
            # Task 2: Non-TS SQL migration under a TS-only type_check profile
            _write_valid_blueprint(
                track_dir / "phase-1-task-2-plan.md",
                target_paths=("db/001.sql",),
                commands=("pytest tests/test_sql.py",),
            )

            # Python repo with `[type_check] cmd = "mypy pkg", extensions = (".py",)` MUST run mypy
            py_tc_profile = RepoProfile(
                type_check=TypeCheckProfile(cmd="mypy pkg", extensions=(".py",)),
            )
            py_calls: list[list[str]] = []
            with patch(
                "conductor_tools.supervisor.subprocess.run",
                side_effect=lambda argv, **kwargs: (
                    py_calls.append(list(argv)),
                    _completed_proc(0),
                )[1],
            ):
                self.assertTrue(
                    supervisor.verify_task_execution(
                        "demo", 1, 1, base_sha="abc1234", cwd=root, profile=py_tc_profile
                    )
                )
            self.assertEqual(
                py_calls,
                [
                    ["pytest", "tests/test_a.py"],
                    ["pytest", "tests/test_b.py"],
                    ["mypy", "pkg"],
                ],
            )

            # TS+Py profile skips `npm run type-check` for `.sql` task outside extensions=(".ts", ".tsx")
            ts_profile = _make_synthetic_ts_py_profile()
            sql_calls: list[list[str]] = []
            with patch(
                "conductor_tools.supervisor.subprocess.run",
                side_effect=lambda argv, **kwargs: (
                    sql_calls.append(list(argv)),
                    _completed_proc(0),
                )[1],
            ):
                self.assertTrue(
                    supervisor.verify_task_execution(
                        "demo", 1, 2, base_sha="abc1234", cwd=root, profile=ts_profile
                    )
                )
            self.assertEqual(sql_calls, [["pytest", "tests/test_sql.py"]])

            # Checkpoint task rejected cleanly
            with self.assertRaises(SupervisorInvariantError):
                supervisor.verify_task_execution(
                    "demo", 1, 3, base_sha="abc1234", cwd=root, profile=ts_profile
                )


# ---------------------------------------------------------------------------
# 4.9 `revert_false_task_completion`
# ---------------------------------------------------------------------------


class TestRevertFalseTaskCompletion(unittest.TestCase):
    """Verify rollback of unverified `[x]` task completions in `plan.md`."""

    def test_reverts_marked_task_commits_and_leaves_tree_clean(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = _init_git_repo(Path(tmpdir) / "repo")
            track_dir = root / "conductor" / "tracks" / "demo"
            plan_rel = "conductor/tracks/demo/plan.md"
            initial_plan = (
                "# Plan\n\n"
                "## Phase 1: Core\n"
                "- [x] Task: Write failing unit tests for `models.py` (TDD Red phase) [commit: deadbeef]\n"
                "    - [x] Create test file\n"
                "- [x] Task: Keep second task untouched [commit: cafebabe]\n"
            )
            _commit_file(root, plan_rel, initial_plan, "conductor(plan): mark Phase 1 Task 1 complete")

            reverted = supervisor.revert_false_task_completion(
                track_dir, phase_num=1, task_num=1, cwd=root
            )
            self.assertTrue(reverted)

            updated = (track_dir / "plan.md").read_text(encoding="utf-8")
            self.assertIn(
                "- [ ] Task: Write failing unit tests for `models.py` (TDD Red phase)\n",
                updated,
            )
            self.assertNotIn("deadbeef", updated)
            self.assertIn(
                "- [x] Task: Keep second task untouched [commit: cafebabe]\n",
                updated,
            )

            latest_subject = _git(root, "log", "-1", "--pretty=%s")
            self.assertEqual(
                latest_subject,
                "conductor(plan): revert unverified completion of Phase 1 Task 1",
            )
            self.assertEqual(_git(root, "status", "--porcelain"), "")

    def test_noop_guards_return_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            track_dir = root / "conductor" / "tracks" / "demo"
            track_dir.mkdir(parents=True)

            # Missing plan.md
            self.assertFalse(supervisor.revert_false_task_completion(track_dir, 1, 1, cwd=root))

            (track_dir / "plan.md").write_text(
                (
                    "# Plan\n\n"
                    "## Phase 1: Core\n"
                    "- [ ] Task: Pending task\n"
                    "- [-] Task: Skipped task\n"
                ),
                encoding="utf-8",
            )
            # Missing phase / task
            self.assertFalse(supervisor.revert_false_task_completion(track_dir, 9, 1, cwd=root))
            self.assertFalse(supervisor.revert_false_task_completion(track_dir, 1, 9, cwd=root))
            # Pending or skipped task
            self.assertFalse(supervisor.revert_false_task_completion(track_dir, 1, 1, cwd=root))
            self.assertFalse(supervisor.revert_false_task_completion(track_dir, 1, 2, cwd=root))

    def test_reverts_scoped_to_target_phase_and_strips_all_sha_formats(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            track_dir = root / "conductor" / "tracks" / "demo"
            track_dir.mkdir(parents=True)
            plan_path = track_dir / "plan.md"
            plan_path.write_text(
                (
                    "# Plan\n\n"
                    "## Phase 1: First\n"
                    "- [x] Task: Shared task name\n\n"
                    "## Phase 2: Second\n"
                    "- [x] Task: Shared task name\n"
                    "- [x] Task: Backtick SHA [commit: `abcdef1`]\n"
                    "- [x] Task: Paren SHA (1234567)\n"
                    "- [x] Task: Bare SHA fedcba9\n"
                    "- [x] Task: Comma SHAs [commit: 1a03972, 6e95f34]\n"
                    "- [x] Task: Adjacent SHAs [commit: 1a03972] [commit: 6e95f34]\n"
                ),
                encoding="utf-8",
            )

            with patch("conductor_tools.supervisor.git_add_and_commit"):
                self.assertTrue(
                    supervisor.revert_false_task_completion(track_dir, phase_num=2, task_num=1, cwd=root)
                )
                self.assertTrue(
                    supervisor.revert_false_task_completion(track_dir, phase_num=2, task_num=2, cwd=root)
                )
                self.assertTrue(
                    supervisor.revert_false_task_completion(track_dir, phase_num=2, task_num=3, cwd=root)
                )
                self.assertTrue(
                    supervisor.revert_false_task_completion(track_dir, phase_num=2, task_num=4, cwd=root)
                )
                self.assertTrue(
                    supervisor.revert_false_task_completion(track_dir, phase_num=2, task_num=5, cwd=root)
                )
                self.assertTrue(
                    supervisor.revert_false_task_completion(track_dir, phase_num=2, task_num=6, cwd=root)
                )

            updated = plan_path.read_text(encoding="utf-8")
            # Phase 1 identical task stays [x]
            self.assertIn("## Phase 1: First\n- [x] Task: Shared task name\n", updated)
            # Phase 2 tasks reverted and all SHA formats stripped
            self.assertIn("## Phase 2: Second\n- [ ] Task: Shared task name\n", updated)
            self.assertIn("- [ ] Task: Backtick SHA\n", updated)
            self.assertIn("- [ ] Task: Paren SHA\n", updated)
            self.assertIn("- [ ] Task: Bare SHA\n", updated)
            self.assertIn("- [ ] Task: Comma SHAs\n", updated)
            self.assertIn("- [ ] Task: Adjacent SHAs\n", updated)

    def test_commit_failure_resilience_reverts_file_warns_and_returns_true(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            track_dir = root / "conductor" / "tracks" / "demo"
            track_dir.mkdir(parents=True)
            plan_path = track_dir / "plan.md"
            plan_path.write_text(
                (
                    "# Plan\n\n"
                    "## Phase 1: Core\n"
                    "- [x] Task: False completion [commit: 1234567]\n"
                ),
                encoding="utf-8",
            )

            stderr_buf = io.StringIO()
            with (
                patch(
                    "conductor_tools.supervisor.git_add_and_commit",
                    side_effect=ProcessExecutionError("commit failed"),
                ),
                patch("sys.stderr", stderr_buf),
            ):
                reverted = supervisor.revert_false_task_completion(
                    track_dir, phase_num=1, task_num=1, cwd=root
                )

            self.assertTrue(reverted)
            self.assertIn("- [ ] Task: False completion\n", plan_path.read_text(encoding="utf-8"))
            self.assertNotIn("1234567", plan_path.read_text(encoding="utf-8"))
            self.assertTrue(stderr_buf.getvalue().strip())


if __name__ == "__main__":
    unittest.main()
