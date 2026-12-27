"""Repository integration smoke tests for `scripts/agent/conductor-auto.py`."""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "agent" / "conductor-auto.py"
CONDUCTOR_TOOLS_DIR = REPO_ROOT / "scripts" / "conductor-tools"

if str(CONDUCTOR_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(CONDUCTOR_TOOLS_DIR))

from conductor_tools.process import (  # noqa: E402
    DEFAULT_CHECKPOINT_MODEL,
    DEFAULT_EXEC_MODEL,
    DEFAULT_PLAN_MODEL,
    DEFAULT_REPAIR_MODEL,
    DEFAULT_REVIEW_MODEL,
    build_agy_command,
    run_agy_turn,
)

_TIMESTAMP_PREFIX_RE = re.compile(
    r"\[(?:\d{4}-\d{2}-\d{2} )?\d{2}:\d{2}:\d{2}\]"
)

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
    """Execute `scripts/agent/conductor-auto.py` via subprocess."""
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
) -> Path:
    """Create a temporary track directory with `plan.md` and `spec.md`."""
    track_dir = root / "temp-track_20261117"
    track_dir.mkdir(parents=True, exist_ok=True)
    (track_dir / "plan.md").write_text(plan_md, encoding="utf-8")
    (track_dir / "spec.md").write_text(spec_md, encoding="utf-8")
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


class TestConductorAutoShimAndLegacyCleanup(unittest.TestCase):
    """Contract tests for the Python-3.6-safe `conductor-auto.py` shim and retired helpers."""

    def test_legacy_plan_parser_and_shell_cmd_parser_deleted(self) -> None:
        self.assertFalse(
            (REPO_ROOT / "scripts" / "agent" / "plan_parser.py").exists(),
            "scripts/agent/plan_parser.py must be deleted once shims delegate to conductor_tools",
        )
        self.assertFalse(
            (REPO_ROOT / "scripts" / "agent" / "shell_cmd_parser.py").exists(),
            "scripts/agent/shell_cmd_parser.py must be deleted once shims delegate to conductor_tools",
        )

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
        self.assertNotIn("importlib", source)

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
            ["--dry-run", "--phase", "1"],
            available_bins=("python3.12", "python3.11"),
        )
        execvp = probe["execvp"]
        self.assertIsNotNone(execvp, "Expected Python 3.6.8 shim to re-exec python3.12 via os.execvp")
        assert isinstance(execvp, list)
        exec_file, exec_args = execvp[0], execvp[1]
        self.assertEqual(Path(str(exec_file)).name, "python3.12")
        self.assertEqual(Path(str(exec_args[0])).name, "python3.12")
        self.assertEqual(Path(str(exec_args[1])).resolve(), SCRIPT_PATH.resolve())
        self.assertEqual(exec_args[2:], ["--dry-run", "--phase", "1"])

    def test_py36_shim_falls_back_to_python311_when_python312_absent(self) -> None:
        probe = _probe_py36_reexec(
            SCRIPT_PATH,
            ["--dry-run"],
            available_bins=("python3.11",),
        )
        execvp = probe["execvp"]
        self.assertIsNotNone(execvp, "Expected Python 3.6.8 shim to fall back to python3.11")
        assert isinstance(execvp, list)
        exec_file, exec_args = execvp[0], execvp[1]
        self.assertEqual(Path(str(exec_file)).name, "python3.11")
        self.assertEqual(Path(str(exec_args[0])).name, "python3.11")
        self.assertEqual(Path(str(exec_args[1])).resolve(), SCRIPT_PATH.resolve())
        self.assertEqual(exec_args[2:], ["--dry-run"])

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

    def test_help_advertises_repo_root_and_brain_dir_and_rejects_removed_flags(self) -> None:
        res = _run_cli(["--help"])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("-C", res.stdout)
        self.assertIn("--repo-root", res.stdout)
        self.assertIn("--brain-dir", res.stdout)
        self.assertNotIn("--unattended", res.stdout)
        self.assertNotIn("--full", res.stdout)

        for removed_flag in ("--unattended", "--full"):
            bad_res = _run_cli([removed_flag])
            self.assertEqual(
                bad_res.returncode,
                2,
                f"Expected argparse exit 2 for removed flag {removed_flag}",
            )


class TestConductorAutoLiveProfileSmoke(unittest.TestCase):
    """End-to-end CLI smoke tests for `conductor-auto.py` against live and synthetic repos."""

    def test_dry_run_against_live_profile_renders_model_matrix_and_planned_dispatches(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            plan_md = (
                "## Phase 1: Core\n"
                "- [ ] Task: Write failing tests (Red phase)\n"
                "- [ ] Task: Implement feature (Green phase)\n"
                "- [ ] Task: Conductor - User Manual Verification 'Phase 1: Core' (Protocol in workflow.md)\n"
            )
            tmp_track = _write_temp_track(tmp_root, plan_md)

            res = _run_cli([str(tmp_track), "--phase", "1", "--dry-run"])
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("Family: gemini-helium", res.stdout)
            self.assertIn("plan=gemini-4-neon-high", res.stdout)
            self.assertIn("exec=gemini-helium-high", res.stdout)
            self.assertIn("repair=gemini-4-neon-high", res.stdout)
            self.assertIn("checkpoint=gemini-helium-medium", res.stdout)
            self.assertIn("review=gemini-4-carbon-medium", res.stdout)
            self.assertIn("[DRY-RUN] Would dispatch Tier 1 planning", res.stdout)
            self.assertIn("[DRY-RUN] Would dispatch Tier 2 execution", res.stdout)
            self.assertIn("[DRY-RUN] Would dispatch Gate 1 checkpoint", res.stdout)
            self.assertIn("[DRY-RUN] Would dispatch Gate 2 review", res.stdout)
            self.assertFalse((tmp_track / "logs" / "conductor-auto.log").exists())

    def test_dry_run_docs_only_phase_uses_2_turn_fast_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            plan_md = (
                "## Phase 1: Docs\n"
                "- [ ] Task: Update docs [exempt: docs]\n"
                "- [ ] Task: Conductor - User Manual Verification 'Phase 1: Docs' (Protocol in workflow.md)\n"
            )
            tmp_track = _write_temp_track(tmp_root, plan_md)

            res = _run_cli([str(tmp_track), "--phase", "1", "--dry-run"])
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("[DRY-RUN] Would skip Tier 1 planning", res.stdout)
            self.assertIn("[DRY-RUN] Would dispatch Tier 2 execution", res.stdout)
            self.assertIn("[DRY-RUN] Would dispatch Gate 1 checkpoint", res.stdout)
            self.assertIn("[DRY-RUN] Would skip Gate 2 review", res.stdout)

    def test_task_targeting_checkpoint_exits_nonzero_with_guidance(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            plan_md = (
                "## Phase 1: Core\n"
                "- [x] Task: Complete core task [commit: abc1234]\n"
                "- [ ] Task: Conductor - User Manual Verification 'Phase 1: Core' (Protocol in workflow.md)\n"
            )
            tmp_track = _write_temp_track(tmp_root, plan_md)

            res = _run_cli([str(tmp_track), "--phase", "1", "--task", "2", "--dry-run"])
            self.assertEqual(res.returncode, 1, res.stderr)
            combined = (res.stdout + res.stderr).lower()
            self.assertIn("checkpoint", combined)
            self.assertIn("omit --task", combined)

    def test_repo_root_flag_rejects_invalid_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            empty_dir = Path(tmpdir)
            res = _run_cli(["-C", str(empty_dir), "--dry-run"])
            self.assertEqual(res.returncode, 1, res.stderr)
            self.assertIn("conductor", (res.stdout + res.stderr).lower())

    def test_portable_synthetic_repo_dry_run_without_profile_toml(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            plan_md = (
                "## Phase 1: Portable\n"
                "- [ ] Task: Implement portable feature\n"
                "- [ ] Task: Conductor - User Manual Verification 'Phase 1: Portable' (Protocol in workflow.md)\n"
            )
            _write_synthetic_repo(tmp_root, plan_md)

            res = _run_cli(["-C", str(tmp_root), "--dry-run"])
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("[DRY-RUN] Would dispatch Tier 1 planning", res.stdout)
            self.assertIn("[DRY-RUN] Would dispatch Gate 1 checkpoint", res.stdout)
            self.assertNotIn("finger-lakes", res.stdout)
            self.assertNotIn("run-jest-container", res.stdout)

    def test_python3_and_python312_dry_run_parity(self) -> None:
        py3 = shutil.which("python3")
        py312 = shutil.which("python3.12")
        if not (py3 and py312):
            self.skipTest("Both python3 and python3.12 are required for parity check")

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            plan_md = (
                "## Phase 1: Parity\n"
                "- [ ] Task: Implement parity check\n"
                "- [ ] Task: Conductor - User Manual Verification 'Phase 1: Parity' (Protocol in workflow.md)\n"
            )
            tmp_track = _write_temp_track(tmp_root, plan_md)

            args = [str(tmp_track), "--phase", "1", "--dry-run"]
            res_py3 = _run_cli(args, python_exe=py3)
            res_py312 = _run_cli(args, python_exe=py312)
            self.assertEqual(res_py3.returncode, res_py312.returncode)
            norm_py3_stdout = _TIMESTAMP_PREFIX_RE.sub("[TS]", res_py3.stdout)
            norm_py312_stdout = _TIMESTAMP_PREFIX_RE.sub("[TS]", res_py312.stdout)
            self.assertIn("[TS]", norm_py3_stdout)
            self.assertEqual(norm_py3_stdout, norm_py312_stdout)
            self.assertEqual(
                _TIMESTAMP_PREFIX_RE.sub("[TS]", res_py3.stderr),
                _TIMESTAMP_PREFIX_RE.sub("[TS]", res_py312.stderr),
            )


class TestAgyCliContract(unittest.TestCase):
    """Contract tests verifying build_agy_command matches the installed agy CLI binary."""

    @unittest.skipUnless(shutil.which("agy"), "agy CLI not installed in environment")
    def test_agy_help_supports_required_flags_and_modes(self) -> None:
        """Asserts installed agy --help advertises all flags and modes used by conductor-auto."""
        res = subprocess.run(
            ["agy", "--help"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
        )
        help_text = res.stdout + res.stderr
        for token in (
            "--mode",
            "--model",
            "--effort",
            "--dangerously-skip-permissions",
            "--output-format",
            "stream-json",
            "--print",
            "plan",
            "auto",
        ):
            self.assertIn(token, help_text)

    @unittest.skipUnless(shutil.which("agy"), "agy CLI not installed in environment")
    def test_build_agy_command_passes_real_agy_flag_parser(self) -> None:
        """Asserts agy flag.Parse accepts build_agy_command output and consumes the prompt under --print."""
        role_configs = [
            ("plan", DEFAULT_PLAN_MODEL, "stream-json", None),
            ("auto", DEFAULT_EXEC_MODEL, "stream-json", None),
            ("auto", DEFAULT_REPAIR_MODEL, "stream-json", None),
            ("auto", DEFAULT_CHECKPOINT_MODEL, "stream-json", None),
            ("auto", DEFAULT_REVIEW_MODEL, "stream-json", None),
            ("auto", "gemini-4-carbon", "stream-json", "medium"),
        ]
        probe_flag = "--__contract_probe__"

        for mode, model, output_format, effort in role_configs:
            cmd = build_agy_command(
                mode=mode,
                model=model,
                prompt="contract check",
                output_format=output_format,
                print_timeout="900s",
                effort=effort,
            )
            res = subprocess.run(
                cmd + [probe_flag],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(
                res.returncode,
                2,
                f"Unexpected exit code for {(mode, model)}: {res.stderr}",
            )
            self.assertIn(
                "flags provided but not defined: -__contract_probe__",
                res.stderr,
            )
            self.assertNotIn("flag needs an argument", res.stderr)

    @unittest.skipUnless(
        bool(shutil.which("agy")) and os.environ.get("CONDUCTOR_LIVE_AGY_TEST") == "1",
        "Set CONDUCTOR_LIVE_AGY_TEST=1 to run live agy smoke test",
    )
    def test_run_agy_turn_live_smoke(self) -> None:
        """Optional live smoke test verifying agy executes a real non-interactive print turn."""
        ret, stdout, stderr = run_agy_turn(
            prompt="Reply with only the single word OK.",
            mode="plan",
            model=DEFAULT_CHECKPOINT_MODEL,
            timeout=60.0,
        )
        self.assertEqual(ret, 0, f"Live agy turn failed: {stderr}")
        self.assertIn("OK", stdout.upper())


if __name__ == "__main__":
    unittest.main()
