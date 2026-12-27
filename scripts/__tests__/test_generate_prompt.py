"""Repository integration smoke tests for `scripts/agent/generate-prompt.py`."""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Optional
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "agent" / "generate-prompt.py"

_REEXEC_HARNESS = r"""
import collections
import errno
import io
import json
import os
import runpy
import shutil
import sys

script_path = sys.argv[1]
cli_args = sys.argv[2:]
result = {"execvp": None, "exit_code": None, "stderr": "", "error_type": None}


class _ExecIntercepted(BaseException):
    pass


def _fake_execvp(file, args):
    if shutil.which(file) is None:
        raise FileNotFoundError(errno.ENOENT, "No such file or directory", file)
    result["execvp"] = [str(file), [str(a) for a in args]]
    raise _ExecIntercepted()


VersionInfo = collections.namedtuple(
    "version_info", "major minor micro releaselevel serial"
)
sys.version_info = VersionInfo(3, 6, 8, "final", 0)
sys.argv = [script_path, *cli_args]
os.execvp = _fake_execvp

real_stdout = sys.stdout
real_stderr = sys.stderr
stdout_buf = io.StringIO()
stderr_buf = io.StringIO()
sys.stdout = stdout_buf
sys.stderr = stderr_buf

try:
    runpy.run_path(script_path, run_name="__main__")
    result["exit_code"] = 0
except _ExecIntercepted:
    pass
except SystemExit as exc:
    code = exc.code
    if code is None:
        result["exit_code"] = 0
    elif isinstance(code, int):
        result["exit_code"] = code
    else:
        stderr_buf.write(str(code))
        result["exit_code"] = 1
except Exception as exc:
    result["error_type"] = type(exc).__name__
    result["exit_code"] = 1
finally:
    sys.stdout = real_stdout
    sys.stderr = real_stderr

result["stderr"] = stderr_buf.getvalue()
real_stdout.write(json.dumps(result) + "\n")
"""


def _probe_py36_reexec(
    script_path: Path,
    cli_args: list[str],
    available_bins: tuple[str, ...],
) -> dict[str, object]:
    """Run `script_path` in an isolated child interpreter with mocked Python 3.6.8 and fake PATH."""
    with tempfile.TemporaryDirectory() as tmpdir:
        fake_bin = Path(tmpdir)
        for name in available_bins:
            stub = fake_bin / name
            stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            stub.chmod(0o755)

        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        env["PATH"] = str(fake_bin)
        proc = subprocess.run(
            [sys.executable, "-c", _REEXEC_HARNESS, str(script_path), *cli_args],
            cwd=str(REPO_ROOT),
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        if proc.returncode != 0 or not lines:
            return {
                "execvp": None,
                "exit_code": proc.returncode,
                "stderr": proc.stderr,
                "error_type": "HarnessFailure",
            }
        try:
            payload = json.loads(lines[-1])
        except ValueError:
            return {
                "execvp": None,
                "exit_code": proc.returncode,
                "stderr": proc.stderr,
                "error_type": "InvalidHarnessJson",
            }
        return payload


def _run_cli(
    args: list[str],
    *,
    python_exe: str = sys.executable,
    cwd: Path = REPO_ROOT,
) -> subprocess.CompletedProcess[str]:
    """Execute `scripts/agent/generate-prompt.py` via subprocess."""
    return subprocess.run(
        [python_exe, str(SCRIPT_PATH), *args],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=20,
    )


def _write_temp_track(
    root: Path,
    plan_md: str,
    spec_md: str = "# Spec\n",
    task_plans: Optional[dict[str, str]] = None,
) -> Path:
    """Create a temporary track directory with `plan.md`, `spec.md`, and optional task plans."""
    track_dir = root / "temp-track_20261117"
    track_dir.mkdir(parents=True, exist_ok=True)
    (track_dir / "plan.md").write_text(plan_md, encoding="utf-8")
    (track_dir / "spec.md").write_text(spec_md, encoding="utf-8")
    if task_plans:
        for filename, content in task_plans.items():
            (track_dir / filename).write_text(content, encoding="utf-8")
    return track_dir


def _write_synthetic_repo(
    root: Path,
    plan_md: str,
    track_name: str = "portable-track_20261117",
    *,
    with_git_dir: bool = True,
) -> Path:
    """Create a minimal standalone repo with `conductor/tracks` and no `conductor/profile.toml`."""
    if with_git_dir:
        (root / ".git").mkdir(parents=True, exist_ok=True)
    conductor_dir = root / "conductor"
    track_dir = conductor_dir / "tracks" / track_name
    track_dir.mkdir(parents=True, exist_ok=True)
    (conductor_dir / "tracks.md").write_text(
        f"# Tracks\n\n- [~] **Track: {track_name}**\n  *Link: [./tracks/{track_name}/](./tracks/{track_name}/)*\n",
        encoding="utf-8",
    )
    (track_dir / "plan.md").write_text(plan_md, encoding="utf-8")
    (track_dir / "spec.md").write_text("# Spec\n", encoding="utf-8")
    return track_dir


class TestGeneratePromptShimContract(unittest.TestCase):
    """Contract tests for the Python-3.6-safe `generate-prompt.py` shim."""

    def test_shim_is_thin_executable_and_python36_syntax_safe(self) -> None:
        self.assertTrue(SCRIPT_PATH.is_file(), f"Missing shim at {SCRIPT_PATH}")
        self.assertTrue(
            os.access(SCRIPT_PATH, os.X_OK),
            f"Expected executable permissions on {SCRIPT_PATH}",
        )

        source = SCRIPT_PATH.read_text(encoding="utf-8")
        lines = source.splitlines()
        self.assertTrue(
            lines and lines[0].startswith("#!/usr/bin/env python3"),
            "Shim must start with #!/usr/bin/env python3 shebang",
        )
        self.assertLessEqual(
            len(lines),
            120,
            f"Expected thin shim (<= 120 lines), got {len(lines)} lines",
        )
        self.assertNotIn("_ShimModuleProxy", source)
        self.assertNotIn("plan_parser", source)
        self.assertNotIn("shell_cmd_parser", source)

        try:
            tree = ast.parse(source, filename=str(SCRIPT_PATH), feature_version=(3, 6))
        except SyntaxError as exc:
            self.fail(
                f"Shim script is incompatible with Python 3.6 grammar at line {exc.lineno}: {exc.msg}"
            )

        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                imported_names = {alias.name for alias in node.names}
                self.assertNotIn(
                    "annotations",
                    imported_names,
                    "Python 3.6 shim must not use `from __future__ import annotations`",
                )

    def test_py36_shim_reexecs_python312_with_forwarded_args(self) -> None:
        probe = _probe_py36_reexec(
            SCRIPT_PATH,
            ["--phase", "1", "--plan"],
            available_bins=("python3.12", "python3.11"),
        )
        execvp = probe["execvp"]
        self.assertIsNotNone(execvp, "Expected Python 3.6.8 shim to re-exec python3.12 via os.execvp")
        assert isinstance(execvp, list)
        exec_file, exec_args = execvp[0], execvp[1]
        self.assertEqual(Path(str(exec_file)).name, "python3.12")
        self.assertEqual(Path(str(exec_args[0])).name, "python3.12")
        self.assertEqual(Path(str(exec_args[1])).resolve(), SCRIPT_PATH.resolve())
        self.assertEqual(exec_args[2:], ["--phase", "1", "--plan"])

    def test_py36_shim_falls_back_to_python311_when_python312_absent(self) -> None:
        probe = _probe_py36_reexec(
            SCRIPT_PATH,
            ["--review", "1"],
            available_bins=("python3.11",),
        )
        execvp = probe["execvp"]
        self.assertIsNotNone(execvp, "Expected Python 3.6.8 shim to fall back to python3.11")
        assert isinstance(execvp, list)
        exec_file, exec_args = execvp[0], execvp[1]
        self.assertEqual(Path(str(exec_file)).name, "python3.11")
        self.assertEqual(Path(str(exec_args[0])).name, "python3.11")
        self.assertEqual(Path(str(exec_args[1])).resolve(), SCRIPT_PATH.resolve())
        self.assertEqual(exec_args[2:], ["--review", "1"])

    def test_py36_shim_fails_cleanly_when_no_python311_plus_available(self) -> None:
        probe = _probe_py36_reexec(SCRIPT_PATH, ["--help"], available_bins=())
        self.assertIsNone(probe["execvp"])
        exit_code = probe["exit_code"]
        self.assertIsInstance(exit_code, int)
        self.assertNotEqual(exit_code, 0)
        stderr = str(probe["stderr"])
        self.assertTrue(
            "3.11" in stderr or "3.12" in stderr,
            f"Expected missing-interpreter diagnostic mentioning 3.11/3.12, got: {stderr!r}",
        )

    def test_help_advertises_new_flags_and_omits_removed_full(self) -> None:
        res = _run_cli(["--help"])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("-C", res.stdout)
        self.assertIn("--repo-root", res.stdout)
        self.assertIn("--review", res.stdout)
        self.assertIn("--report-path", res.stdout)
        self.assertNotIn("--full", res.stdout)


class TestGeneratePromptLiveProfileSmoke(unittest.TestCase):
    """End-to-end CLI smoke tests against live `conductor/profile.toml` and synthetic repos."""

    def test_rejects_removed_full_flag(self) -> None:
        for argv in (["1", "1", "--full"], ["--full"]):
            res = _run_cli(argv)
            self.assertEqual(res.returncode, 2, f"Expected argparse exit 2 for {argv}")
            self.assertIn("unrecognized arguments: --full", res.stderr)

    def test_review_flag_and_report_path_against_live_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            plan_md = (
                "## Phase 1: Core\n"
                "- [x] Task: Implement core feature [commit: abc1234]\n"
            )
            tmp_track = _write_temp_track(tmp_root, plan_md)
            custom_report = tmp_root / "custom-phase-1-review.md"

            res = _run_cli(
                [
                    "-C",
                    str(REPO_ROOT),
                    "--review",
                    "--track",
                    str(tmp_track),
                    "1",
                    "--report-path",
                    str(custom_report),
                ]
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("/conductor:review", res.stdout)
            self.assertIn("Phase 1", res.stdout)
            self.assertIn(str(custom_report), res.stdout)

    def test_repo_root_flag_rejects_directory_without_conductor(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            empty_dir = Path(tmpdir)
            res = _run_cli(["-C", str(empty_dir), "--plan"])
            self.assertEqual(res.returncode, 1, res.stderr)
            self.assertIn("conductor", res.stderr.lower())

    def test_plan_and_green_exec_use_live_finger_lakes_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            plan_md = (
                "## Phase 1: Widget\n"
                "- [x] Task: test(lib): write failing widget tests [commit: abc1234]\n"
                "- [ ] Task: Implement widget helper\n"
                "    - [ ] Implement `lib/widget.ts` and pass `lib/widget.test.ts`\n"
            )
            task2_plan = (
                "# Phase 1 Task 2 Plan\n\n"
                "## Target Files\n"
                "- `lib/widget.ts`\n\n"
                "## Execution Verification Protocol\n"
                "- Run `./scripts/containers/run-jest-container.sh lib/widget.test.ts`\n"
            )
            tmp_track = _write_temp_track(
                tmp_root,
                plan_md,
                task_plans={"phase-1-task-2-plan.md": task2_plan},
            )

            plan_res = _run_cli(["1", "2", "--plan", "--track", str(tmp_track)])
            self.assertEqual(plan_res.returncode, 0, plan_res.stderr)
            self.assertIn("Plan Phase 1 Task 2 only", plan_res.stdout)
            self.assertIn("conductor/code_styleguides/typescript.md", plan_res.stdout)
            self.assertIn("KEY=VALUE", plan_res.stdout)
            self.assertIn("pipes", plan_res.stdout)

            exec_res = _run_cli(["1", "2", "--exec", "--track", str(tmp_track)])
            self.assertEqual(exec_res.returncode, 0, exec_res.stderr)
            self.assertIn("Targeted Verification (Green Phase)", exec_res.stdout)
            self.assertIn(
                "./scripts/containers/run-jest-container.sh lib/widget.test.ts",
                exec_res.stdout,
            )
            self.assertIn("npm run type-check", exec_res.stdout)

    def test_red_classification_handles_test_prefix_and_strips_static_analysis(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            plan_md = (
                "## Phase 1: Widget\n"
                "- [ ] Task: test(lib): verify widget invariants\n"
                "    - [ ] Run `./scripts/containers/run-jest-container.sh lib/widget.test.ts` and `npm run type-check`\n"
            )
            tmp_track = _write_temp_track(tmp_root, plan_md)

            res = _run_cli(
                ["1", "1", "--exec", "--skip-plan", "--track", str(tmp_track)]
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("Targeted Verification (Red Phase)", res.stdout)
            verification_section = res.stdout.split(
                "2. Targeted Verification (Red Phase):", 1
            )[1]
            self.assertIn(
                "./scripts/containers/run-jest-container.sh lib/widget.test.ts",
                verification_section,
            )
            self.assertNotIn("npm run type-check", verification_section)

    def test_exempt_known_category_uses_live_profile_and_unknown_category_fails_fast(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            plan_md = (
                "## Phase 1: Infra\n"
                "- [ ] Task: Update CI config [exempt: infra]\n"
                "- [ ] Task: Unknown exempt task [exempt: unknowncat]\n"
            )
            tmp_track = _write_temp_track(tmp_root, plan_md)

            known_res = _run_cli(
                ["1", "1", "--exec", "--skip-plan", "--track", str(tmp_track)]
            )
            self.assertEqual(known_res.returncode, 0, known_res.stderr)
            self.assertIn("npm run lint", known_res.stdout)
            self.assertIn("chore(", known_res.stdout)

            unknown_res = _run_cli(
                ["1", "2", "--exec", "--skip-plan", "--track", str(tmp_track)]
            )
            self.assertEqual(unknown_res.returncode, 1, unknown_res.stderr)
            self.assertIn("unknowncat", unknown_res.stderr.lower())

    def test_checkpoint_unattended_and_recovery_prompts_with_live_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            plan_md = (
                "## Phase 1: Schema\n"
                "- [x] Task: Update `supabase/migrations/001.sql` [commit: abc1234]\n"
                "- [ ] Task: Conductor - User Manual Verification 'Phase 1: Schema' (Protocol in workflow.md)\n"
            )
            tmp_track = _write_temp_track(tmp_root, plan_md)

            ckpt_res = _run_cli(
                ["--track", str(tmp_track), "--phase", "1", "--checkpoint", "-u"]
            )
            self.assertEqual(ckpt_res.returncode, 0, ckpt_res.stderr)
            self.assertIn("Unattended Execution Mode", ckpt_res.stdout)
            self.assertNotIn("ask_question", ckpt_res.stdout)
            self.assertIn("Database / Schema Phase", ckpt_res.stdout)

            rec_res = _run_cli(
                ["--track", str(tmp_track), "--recovery", "1", "1"]
            )
            self.assertEqual(rec_res.returncode, 0, rec_res.stderr)
            self.assertIn("Recover uncommitted changes", rec_res.stdout)

    def test_portable_synthetic_repo_without_profile_and_python3_vs_python312_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            plan_md = (
                "## Phase 1: Portable\n"
                "- [ ] Task: Build portable feature\n"
            )
            _write_synthetic_repo(tmp_root, plan_md)

            res = _run_cli(["-C", str(tmp_root), "1", "1", "--plan"])
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("Plan Phase 1 Task 1 only", res.stdout)
            self.assertNotIn("run-jest-container", res.stdout)
            self.assertNotIn("finger-lakes", res.stdout)
            self.assertNotIn("code_styleguides/typescript.md", res.stdout)

            py3 = shutil.which("python3")
            py312 = shutil.which("python3.12")
            if py3 and py312:
                live_track = _write_temp_track(
                    tmp_root / "live-parity",
                    "## Phase 1: Parity\n- [ ] Task: Check python3 vs python3.12 parity\n",
                )
                parity_args = ["1", "1", "--plan", "--track", str(live_track)]
                res_py3 = _run_cli(parity_args, python_exe=py3)
                res_py312 = _run_cli(parity_args, python_exe=py312)
                self.assertEqual(res_py3.returncode, res_py312.returncode)
                self.assertEqual(res_py3.stdout, res_py312.stdout)
                self.assertEqual(res_py3.stderr, res_py312.stderr)


if __name__ == "__main__":
    unittest.main()
