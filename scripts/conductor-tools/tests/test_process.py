"""Unit tests for `conductor_tools.process` CLI command assembly, subprocess execution, and model resolution."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import MagicMock, patch

from conductor_tools import models, streaming
import conductor_tools.process as process
from conductor_tools.process import (
    DEFAULT_CHECKPOINT_MODEL,
    DEFAULT_EXEC_MODEL,
    DEFAULT_MODEL_FAMILY,
    DEFAULT_PLAN_MODEL,
    DEFAULT_REPAIR_MODEL,
    DEFAULT_REVIEW_MODEL,
    ROLE_EFFORT_MAP,
    _drain_stdout_readline,
    _drain_stdout_select,
    _enforce_deadline,
    _has_real_fd,
    _stream_agy_process,
    _terminate_process_group,
    build_agy_command,
    format_resume_command,
    parse_timeout,
    resolve_model_config,
    run_agy_turn,
)
from conductor_tools.models import ProcessExecutionError, TurnStreamConfig
from conductor_tools.profile import ModelsProfile, RepoProfile
from conductor_tools.streaming import DualLogger, _StreamJsonTracker, _TurnOutputSink


class TestProcessModuleContract(unittest.TestCase):
    """Verify domain model/streaming reuse and default model matrix constants."""

    def test_reuses_models_and_streaming_without_redeclaration(self) -> None:
        self.assertIs(process.ProcessExecutionError, models.ProcessExecutionError)
        self.assertIs(process.TurnStreamConfig, models.TurnStreamConfig)
        self.assertIs(process.DualLogger, streaming.DualLogger)
        self.assertIs(process._TurnOutputSink, streaming._TurnOutputSink)

    def test_default_model_matrix_constants(self) -> None:
        self.assertEqual(DEFAULT_MODEL_FAMILY, "gemini-helium")
        self.assertEqual(
            ROLE_EFFORT_MAP,
            {
                "plan": "high",
                "exec": "high",
                "repair": "high",
                "checkpoint": "medium",
                "review": "xhigh",
            },
        )
        self.assertEqual(DEFAULT_PLAN_MODEL, "gemini-helium-high")
        self.assertEqual(DEFAULT_EXEC_MODEL, "gemini-helium-high")
        self.assertEqual(DEFAULT_REPAIR_MODEL, "gemini-helium-high")
        self.assertEqual(DEFAULT_CHECKPOINT_MODEL, "gemini-helium-medium")
        self.assertEqual(DEFAULT_REVIEW_MODEL, "gemini-helium-xhigh")


class TestBuildAgyCommand(unittest.TestCase):
    """Verify `build_agy_command` flag ordering and optional flag injection."""

    def test_strict_flag_ordering_before_print(self) -> None:
        cmd = build_agy_command(
            mode="plan",
            model=DEFAULT_PLAN_MODEL,
            prompt="Plan task 1",
        )
        self.assertEqual(cmd[0], "agy")
        self.assertEqual(cmd[-2:], ["--print", "Plan task 1"])

        print_idx = cmd.index("--print")
        mode_idx = cmd.index("--mode")
        model_idx = cmd.index("--model")
        skip_idx = cmd.index("--dangerously-skip-permissions")

        self.assertLess(mode_idx, print_idx)
        self.assertEqual(cmd[mode_idx + 1], "plan")
        self.assertLess(model_idx, print_idx)
        self.assertEqual(cmd[model_idx + 1], DEFAULT_PLAN_MODEL)
        self.assertLess(skip_idx, print_idx)

    def test_output_format_placement_and_omission(self) -> None:
        cmd_with = build_agy_command(
            mode="plan",
            model=DEFAULT_PLAN_MODEL,
            prompt="hello",
            output_format="stream-json",
        )
        print_idx = cmd_with.index("--print")
        fmt_idx = cmd_with.index("--output-format")
        self.assertLess(fmt_idx, print_idx)
        self.assertEqual(cmd_with[fmt_idx : fmt_idx + 2], ["--output-format", "stream-json"])

        for omitted in (None, ""):
            with self.subTest(output_format=omitted):
                cmd_without = build_agy_command(
                    mode="plan",
                    model=DEFAULT_PLAN_MODEL,
                    prompt="hello",
                    output_format=omitted,
                )
                self.assertNotIn("--output-format", cmd_without)

    def test_print_timeout_placement_and_omission(self) -> None:
        cmd_with = build_agy_command(
            mode="agent",
            model=DEFAULT_EXEC_MODEL,
            prompt="run task",
            print_timeout="900s",
        )
        print_idx = cmd_with.index("--print")
        timeout_idx = cmd_with.index("--print-timeout")
        self.assertLess(timeout_idx, print_idx)
        self.assertEqual(cmd_with[timeout_idx : timeout_idx + 2], ["--print-timeout", "900s"])

        for omitted in (None, ""):
            with self.subTest(print_timeout=omitted):
                cmd_without = build_agy_command(
                    mode="agent",
                    model=DEFAULT_EXEC_MODEL,
                    prompt="run task",
                    print_timeout=omitted,
                )
                self.assertNotIn("--print-timeout", cmd_without)

    def test_extra_flags_placement_and_order_preservation(self) -> None:
        cmd = build_agy_command(
            mode="plan",
            model=DEFAULT_REVIEW_MODEL,
            prompt="review phase",
            extra_flags=["--conversation", "conv-1", "--verbose"],
            output_format="stream-json",
            print_timeout="600s",
        )
        self.assertEqual(cmd[-2:], ["--print", "review phase"])
        print_idx = cmd.index("--print")
        conv_idx = cmd.index("--conversation")
        verbose_idx = cmd.index("--verbose")
        fmt_idx = cmd.index("--output-format")
        timeout_idx = cmd.index("--print-timeout")

        self.assertLess(conv_idx, print_idx)
        self.assertEqual(cmd[conv_idx : conv_idx + 2], ["--conversation", "conv-1"])
        self.assertLess(conv_idx, verbose_idx)
        self.assertLess(verbose_idx, print_idx)
        self.assertLess(fmt_idx, print_idx)
        self.assertLess(timeout_idx, print_idx)

    def test_effort_placement_and_omission(self) -> None:
        cmd_with = build_agy_command(
            mode="plan",
            model="gemini-4-neon",
            prompt="plan with effort",
            effort="high",
        )
        print_idx = cmd_with.index("--print")
        effort_idx = cmd_with.index("--effort")
        self.assertLess(effort_idx, print_idx)
        self.assertEqual(cmd_with[effort_idx : effort_idx + 2], ["--effort", "high"])

        for omitted in (None, "", "   "):
            with self.subTest(effort=omitted):
                cmd_without = build_agy_command(
                    mode="plan",
                    model=DEFAULT_PLAN_MODEL,
                    prompt="plan without effort",
                    effort=omitted,
                )
                self.assertNotIn("--effort", cmd_without)


class TestParseTimeoutAndResumeCommand(unittest.TestCase):
    """Verify `parse_timeout` parsing/validation and `format_resume_command` templates."""

    def test_parse_timeout_valid_inputs(self) -> None:
        cases = [
            (900, 900.0),
            (12.5, 12.5),
            (0, 0.0),
            ("15m", 900.0),
            ("1.5m", 90.0),
            ("45s", 45.0),
            (" 1h ", 3600.0),
            ("2H", 7200.0),
            ("120", 120.0),
            ("0s", 0.0),
            ("-5", -5.0),
            (-10, -10.0),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                result = parse_timeout(raw)
                self.assertIsInstance(result, float)
                self.assertAlmostEqual(result, expected)

    def test_parse_timeout_invalid_inputs_raise_value_error(self) -> None:
        invalid_cases = [
            "",
            "   ",
            "abc",
            "15x",
            "m",
            "nan",
            "inf",
            "-inf",
            float("nan"),
            float("inf"),
            True,
            False,
        ]
        for raw in invalid_cases:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    parse_timeout(raw)

    def test_format_resume_command_valid_and_fallback(self) -> None:
        self.assertEqual(
            format_resume_command("abc-123", 5),
            'agy --conversation abc-123 "Apply the review suggestions from phase-5-review.md"',
        )
        for missing in (None, "", "   "):
            with self.subTest(conv_id=missing):
                self.assertEqual(
                    format_resume_command(missing, 3),
                    'agy --conversation <conversation-id> "Apply the review suggestions from phase-3-review.md"',
                )


class TestProcessGroupTerminationAndHelpers(unittest.TestCase):
    """Verify POSIX process-group termination, fd detection, and deadline enforcement."""

    def test_terminate_process_group_sigterm_clean_exit(self) -> None:
        proc = MagicMock()
        proc.wait.return_value = 0

        with (
            patch("conductor_tools.process.os.getpgid", return_value=12345) as mock_getpgid,
            patch("conductor_tools.process.os.killpg") as mock_killpg,
        ):
            _terminate_process_group(999, proc=proc, grace_seconds=1.5)

        mock_getpgid.assert_called_once_with(999)
        mock_killpg.assert_called_once_with(12345, signal.SIGTERM)
        proc.wait.assert_called_once_with(timeout=1.5)

    def test_terminate_process_group_escalates_to_sigkill_on_timeout(self) -> None:
        proc = MagicMock()
        proc.wait.side_effect = subprocess.TimeoutExpired(cmd="agy", timeout=1.0)

        with (
            patch("conductor_tools.process.os.getpgid", return_value=12345),
            patch("conductor_tools.process.os.killpg") as mock_killpg,
        ):
            _terminate_process_group(999, proc=proc, grace_seconds=1.0)

        self.assertEqual(
            mock_killpg.call_args_list,
            [
                unittest.mock.call(12345, signal.SIGTERM),
                unittest.mock.call(12345, signal.SIGKILL),
            ],
        )
        self.assertEqual(proc.wait.call_count, 2)

    def test_terminate_process_group_reaps_sigterm_ignoring_child(self) -> None:
        script = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)"
        proc = subprocess.Popen([sys.executable, "-c", script], start_new_session=True)
        time.sleep(0.05)
        _terminate_process_group(proc.pid, proc=proc, grace_seconds=0.05)
        self.assertIsNotNone(proc.returncode)

    def test_terminate_process_group_fallback_and_error_resilience(self) -> None:
        # 1. os.getpgid raises ProcessLookupError -> falls back to pgid = pid
        proc = MagicMock()
        proc.wait.return_value = 0
        with (
            patch("conductor_tools.process.os.getpgid", side_effect=ProcessLookupError),
            patch("conductor_tools.process.os.killpg") as mock_killpg,
        ):
            _terminate_process_group(4321, proc=proc)
        mock_killpg.assert_called_once_with(4321, signal.SIGTERM)

        # 2. SIGTERM raises ProcessLookupError -> returns cleanly without wait or SIGKILL
        proc2 = MagicMock()
        with (
            patch("conductor_tools.process.os.getpgid", return_value=4321),
            patch("conductor_tools.process.os.killpg", side_effect=ProcessLookupError),
        ):
            _terminate_process_group(4321, proc=proc2)
        proc2.wait.assert_not_called()

        # 3. proc is None -> sends SIGTERM only and does not raise
        with (
            patch("conductor_tools.process.os.getpgid", return_value=4321),
            patch("conductor_tools.process.os.killpg") as mock_killpg,
        ):
            _terminate_process_group(4321, proc=None)
        mock_killpg.assert_called_once_with(4321, signal.SIGTERM)

        # 4. SIGKILL raises ProcessLookupError -> suppressed cleanly
        proc3 = MagicMock()
        proc3.wait.side_effect = subprocess.TimeoutExpired(cmd="agy", timeout=0.5)
        with (
            patch("conductor_tools.process.os.getpgid", return_value=4321),
            patch(
                "conductor_tools.process.os.killpg",
                side_effect=[None, ProcessLookupError],
            ) as mock_killpg,
        ):
            _terminate_process_group(4321, proc=proc3, grace_seconds=0.5)
        self.assertEqual(mock_killpg.call_count, 2)

    def test_has_real_fd(self) -> None:
        r_fd, w_fd = os.pipe()
        try:
            with os.fdopen(r_fd, "r", encoding="utf-8") as reader:
                self.assertTrue(_has_real_fd(reader))
        finally:
            os.close(w_fd)

        self.assertFalse(_has_real_fd(None))
        self.assertFalse(_has_real_fd(io.StringIO("synthetic")))

        neg_fd_stream = MagicMock()
        neg_fd_stream.fileno.return_value = -1
        self.assertFalse(_has_real_fd(neg_fd_stream))

        bool_fd_stream = MagicMock()
        bool_fd_stream.fileno.return_value = True
        self.assertFalse(_has_real_fd(bool_fd_stream))

        unsupported_stream = MagicMock()
        unsupported_stream.fileno.side_effect = io.UnsupportedOperation("no fd")
        self.assertFalse(_has_real_fd(unsupported_stream))

    def test_enforce_deadline_remaining_and_expired(self) -> None:
        proc = MagicMock()
        proc.pid = 777

        with patch("conductor_tools.process.time.monotonic", return_value=100.0):
            remaining = _enforce_deadline(proc, deadline=112.5, timeout=30.0)
        self.assertAlmostEqual(remaining, 12.5)

        with (
            patch("conductor_tools.process.time.monotonic", return_value=130.0),
            patch("conductor_tools.process._terminate_process_group") as mock_term,
        ):
            with self.assertRaises(ProcessExecutionError) as ctx:
                _enforce_deadline(proc, deadline=130.0, timeout=30.0)
        self.assertIn("timed out", str(ctx.exception).lower())
        mock_term.assert_called_once_with(777, proc)


class TestDrainStdoutSelectAndReadline(unittest.TestCase):
    """Verify real-pipe `select()` draining, UTF-8 reassembly, heartbeats, and readline fallback."""

    def test_drain_stdout_select_multiline_burst_and_partial_chunks(self) -> None:
        r_fd, w_fd = os.pipe()
        log_buf = io.StringIO()
        stdout_buf = io.StringIO()
        logger = DualLogger(stdout_stream=stdout_buf, stderr_stream=io.StringIO())
        sink = _TurnOutputSink(log_handle=log_buf, logger=logger, tracker=_StreamJsonTracker())
        stdout_chunks: list[str] = []

        def writer() -> None:
            try:
                os.write(w_fd, b"line 1\nline 2\npart")
                time.sleep(0.03)
                os.write(w_fd, b"ial 3\nfinal without newline")
            finally:
                os.close(w_fd)

        t = threading.Thread(target=writer, daemon=True)
        t.start()
        try:
            with os.fdopen(r_fd, "r", encoding="utf-8") as reader:
                proc = MagicMock()
                proc.pid = 1001
                proc.stdout = reader
                _drain_stdout_select(
                    proc=proc,
                    sink=sink,
                    stdout_chunks=stdout_chunks,
                    start_time=time.monotonic(),
                    timeout=5.0,
                    heartbeat_interval=0.0,
                )
        finally:
            t.join(timeout=2.0)

        self.assertEqual(
            stdout_chunks,
            ["line 1\n", "line 2\n", "partial 3\n", "final without newline"],
        )
        self.assertEqual(
            log_buf.getvalue(),
            "line 1\nline 2\npartial 3\nfinal without newline",
        )

    def test_drain_stdout_select_split_multibyte_utf8(self) -> None:
        r_fd, w_fd = os.pipe()
        log_buf = io.StringIO()
        stdout_buf = io.StringIO()
        logger = DualLogger(stdout_stream=stdout_buf, stderr_stream=io.StringIO())
        sink = _TurnOutputSink(log_handle=log_buf, logger=logger, tracker=_StreamJsonTracker())
        stdout_chunks: list[str] = []

        rocket_bytes = "🚀".encode("utf-8")
        self.assertEqual(len(rocket_bytes), 4)

        def writer() -> None:
            try:
                os.write(w_fd, b"go " + rocket_bytes[:2])
                time.sleep(0.03)
                os.write(w_fd, rocket_bytes[2:] + b"\n")
            finally:
                os.close(w_fd)

        t = threading.Thread(target=writer, daemon=True)
        t.start()
        try:
            with os.fdopen(r_fd, "r", encoding="utf-8") as reader:
                proc = MagicMock()
                proc.pid = 1002
                proc.stdout = reader
                _drain_stdout_select(
                    proc=proc,
                    sink=sink,
                    stdout_chunks=stdout_chunks,
                    start_time=time.monotonic(),
                    timeout=5.0,
                    heartbeat_interval=0.0,
                )
        finally:
            t.join(timeout=2.0)

        self.assertEqual(stdout_chunks, ["go 🚀\n"])
        self.assertEqual(log_buf.getvalue(), "go 🚀\n")

    def test_drain_stdout_select_heartbeat_wakeup_and_disable_mode(self) -> None:
        # Active heartbeat fires during pipe silence
        r_fd, w_fd = os.pipe()
        stdout_buf = io.StringIO()
        logger = DualLogger(stdout_stream=stdout_buf, stderr_stream=io.StringIO())
        sink = _TurnOutputSink(log_handle=io.StringIO(), logger=logger, tracker=_StreamJsonTracker())
        stdout_chunks: list[str] = []

        def delayed_writer() -> None:
            try:
                time.sleep(0.14)
                os.write(w_fd, b"done\n")
            finally:
                os.close(w_fd)

        t = threading.Thread(target=delayed_writer, daemon=True)
        t.start()
        try:
            with os.fdopen(r_fd, "r", encoding="utf-8") as reader:
                proc = MagicMock()
                proc.pid = 1003
                proc.stdout = reader
                _drain_stdout_select(
                    proc=proc,
                    sink=sink,
                    stdout_chunks=stdout_chunks,
                    start_time=time.monotonic(),
                    timeout=5.0,
                    heartbeat_interval=0.04,
                )
        finally:
            t.join(timeout=2.0)

        self.assertIn("Still running", stdout_buf.getvalue())
        self.assertEqual(stdout_chunks, ["done\n"])

        # Disabled heartbeat (0.0) passes positive remaining timeout to select.select and emits no heartbeat
        r_fd2, w_fd2 = os.pipe()
        stdout_buf2 = io.StringIO()
        logger2 = DualLogger(stdout_stream=stdout_buf2, stderr_stream=io.StringIO())
        sink2 = _TurnOutputSink(log_handle=io.StringIO(), logger=logger2, tracker=_StreamJsonTracker())
        stdout_chunks2: list[str] = []
        observed_select_timeouts: list[float] = []
        real_select = select.select

        def spy_select(rlist, wlist, xlist, timeout=None):
            observed_select_timeouts.append(timeout)
            return real_select(rlist, wlist, xlist, timeout)

        os.write(w_fd2, b"fast\n")
        os.close(w_fd2)
        with (
            os.fdopen(r_fd2, "r", encoding="utf-8") as reader2,
            patch("conductor_tools.process.select.select", side_effect=spy_select),
        ):
            proc2 = MagicMock()
            proc2.pid = 1004
            proc2.stdout = reader2
            _drain_stdout_select(
                proc=proc2,
                sink=sink2,
                stdout_chunks=stdout_chunks2,
                start_time=time.monotonic(),
                timeout=10.0,
                heartbeat_interval=0.0,
            )

        self.assertTrue(observed_select_timeouts)
        self.assertTrue(all(t is not None and t > 1.0 for t in observed_select_timeouts))
        self.assertNotIn("Still running", stdout_buf2.getvalue())
        self.assertEqual(stdout_chunks2, ["fast\n"])

    def test_drain_stdout_select_timeout_enforcement(self) -> None:
        r_fd, w_fd = os.pipe()
        sink = _TurnOutputSink(log_handle=io.StringIO(), logger=None, tracker=_StreamJsonTracker())
        stdout_chunks: list[str] = []
        captured = io.StringIO()
        try:
            with (
                os.fdopen(r_fd, "r", encoding="utf-8") as reader,
                contextlib.redirect_stdout(captured),
                patch("conductor_tools.process._terminate_process_group") as mock_term,
            ):
                proc = MagicMock()
                proc.pid = 1005
                proc.stdout = reader
                with self.assertRaises(ProcessExecutionError) as ctx:
                    _drain_stdout_select(
                        proc=proc,
                        sink=sink,
                        stdout_chunks=stdout_chunks,
                        start_time=time.monotonic(),
                        timeout=0.05,
                        heartbeat_interval=0.02,
                    )
        finally:
            os.close(w_fd)

        self.assertIn("timed out", str(ctx.exception).lower())
        mock_term.assert_called_once_with(1005, proc)

    def test_drain_stdout_select_preserves_unicode_line_separators_in_ndjson(self) -> None:
        r_fd, w_fd = os.pipe()
        tracker = _StreamJsonTracker()
        stdout_buf = io.StringIO()
        logger = DualLogger(stdout_stream=stdout_buf, stderr_stream=io.StringIO())
        sink = _TurnOutputSink(log_handle=io.StringIO(), logger=logger, tracker=tracker)
        stdout_chunks: list[str] = []

        payload = (
            json.dumps(
                {"event": "result", "result": {"status": "DONE", "response": "lineA\u2028lineB\u2029lineC"}},
                ensure_ascii=False,
            )
            + "\n"
        )
        os.write(w_fd, payload.encode("utf-8"))
        os.close(w_fd)
        with os.fdopen(r_fd, "r", encoding="utf-8") as reader:
            proc = MagicMock()
            proc.pid = 1008
            proc.stdout = reader
            _drain_stdout_select(
                proc=proc,
                sink=sink,
                stdout_chunks=stdout_chunks,
                start_time=time.monotonic(),
                timeout=5.0,
                heartbeat_interval=0.0,
            )

        self.assertTrue(tracker.saw_stream_json)
        self.assertEqual(tracker.final_response, "lineA\u2028lineB\u2029lineC")
        self.assertEqual(stdout_chunks, [payload])

    def test_drain_stdout_readline_drains_and_enforces_deadline(self) -> None:
        sink = _TurnOutputSink(
            log_handle=io.StringIO(),
            logger=DualLogger(stdout_stream=io.StringIO(), stderr_stream=io.StringIO()),
            tracker=_StreamJsonTracker(),
        )
        stdout_chunks: list[str] = []
        proc = MagicMock()
        proc.pid = 1006
        proc.stdout = io.StringIO("a\nb\n")

        _drain_stdout_readline(
            proc=proc,
            sink=sink,
            stdout_chunks=stdout_chunks,
            deadline=time.monotonic() + 10.0,
            timeout=10.0,
        )
        self.assertEqual(stdout_chunks, ["a\n", "b\n"])

        # Expired deadline terminates process group and raises ProcessExecutionError
        proc_expired = MagicMock()
        proc_expired.pid = 1007
        proc_expired.stdout = io.StringIO("x\ny\n")
        with (
            patch("conductor_tools.process.time.monotonic", return_value=200.0),
            patch("conductor_tools.process._terminate_process_group") as mock_term,
        ):
            with self.assertRaises(ProcessExecutionError):
                _drain_stdout_readline(
                    proc=proc_expired,
                    sink=sink,
                    stdout_chunks=[],
                    deadline=199.0,
                    timeout=5.0,
                )
        mock_term.assert_called_once_with(1007, proc_expired)


class TestStreamAgyProcessAndRunAgyTurn(unittest.TestCase):
    """Verify `_stream_agy_process` and `run_agy_turn` streaming, non-streaming, and cleanup behavior."""

    def test_dead_proc_stdin_write_path_removed(self) -> None:
        proc = MagicMock()
        proc.pid = 2001
        proc.stdin = MagicMock()
        proc.stdin.write.side_effect = AssertionError("dead proc.stdin.write path must be removed")
        proc.stdin.flush.side_effect = AssertionError("dead proc.stdin.flush path must be removed")
        proc.stdin.close.side_effect = AssertionError("dead proc.stdin.close path must be removed")
        proc.stdout = io.StringIO("ok\n")
        proc.stderr = io.StringIO("")
        proc.wait.return_value = 0
        proc.returncode = 0

        logger = DualLogger(stdout_stream=io.StringIO(), stderr_stream=io.StringIO())
        rc, out, err = _stream_agy_process(
            proc=proc,
            prompt="do not write to stdin",
            mode="plan",
            model=DEFAULT_PLAN_MODEL,
            timeout=10.0,
            effective_log_file=None,
            logger=logger,
            heartbeat_interval=0.0,
        )

        self.assertEqual((rc, out, err), (0, "ok\n", ""))
        proc.stdin.write.assert_not_called()
        proc.stdin.flush.assert_not_called()
        proc.stdin.close.assert_not_called()

    def test_non_streaming_run_agy_turn_contract_and_logging(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            explicit_log = tmp_path / "logs" / "turn.log"
            mock_proc = MagicMock()
            mock_proc.pid = 3001
            mock_proc.returncode = 0
            mock_proc.communicate.return_value = ("assistant output", "minor warning")

            with patch("conductor_tools.process.subprocess.Popen", return_value=mock_proc) as mock_popen:
                rc, out, err = run_agy_turn(
                    prompt="Implement feature X",
                    mode="agent",
                    model=DEFAULT_EXEC_MODEL,
                    timeout=900.0,
                    cwd=tmp_path,
                    log_file=explicit_log,
                )

            self.assertEqual((rc, out, err), (0, "assistant output", "minor warning"))
            cmd = mock_popen.call_args.args[0]
            kwargs = mock_popen.call_args.kwargs
            self.assertEqual(cmd[-2:], ["--print", "Implement feature X"])
            self.assertIn("--print-timeout", cmd)
            pt_idx = cmd.index("--print-timeout")
            self.assertEqual(cmd[pt_idx + 1], "900s")
            self.assertLess(pt_idx, cmd.index("--print"))
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(kwargs["stdout"], subprocess.PIPE)
            self.assertEqual(kwargs["stderr"], subprocess.PIPE)
            self.assertTrue(kwargs["text"])
            self.assertTrue(kwargs["start_new_session"])
            self.assertEqual(kwargs["cwd"], tmp_path)
            mock_proc.communicate.assert_called_once_with(timeout=900.0)

            log_text = explicit_log.read_text(encoding="utf-8")
            self.assertIn("Implement feature X", log_text)
            self.assertIn("assistant output", log_text)
            self.assertIn("minor warning", log_text)
            self.assertIn("0", log_text)

            # cwd=None defaults to Path.cwd() and log_file=None falls back to stream_config.logger.log_file
            logger_log = tmp_path / "logs" / "logger-fallback.log"
            logger = DualLogger(
                log_file=logger_log,
                stdout_stream=io.StringIO(),
                stderr_stream=io.StringIO(),
            )
            mock_proc2 = MagicMock()
            mock_proc2.pid = 3002
            mock_proc2.returncode = 0
            mock_proc2.communicate.return_value = ("fallback ok", "")

            with patch("conductor_tools.process.subprocess.Popen", return_value=mock_proc2) as mock_popen2:
                run_agy_turn(
                    prompt="Fallback check",
                    mode="plan",
                    model=DEFAULT_PLAN_MODEL,
                    timeout=60.0,
                    cwd=None,
                    log_file=None,
                    stream_config=TurnStreamConfig(stream=False, logger=logger),
                )

            self.assertEqual(Path(mock_popen2.call_args.kwargs["cwd"]), Path.cwd())
            self.assertIn("fallback ok", logger_log.read_text(encoding="utf-8"))

    def test_non_streaming_timeout_and_keyboard_interrupt_cleanup(self) -> None:
        # TimeoutExpired -> SIGTERM then SIGKILL on wait timeout -> ProcessExecutionError
        mock_proc = MagicMock()
        mock_proc.pid = 3003
        mock_proc.communicate.side_effect = subprocess.TimeoutExpired(cmd="agy", timeout=5.0)
        mock_proc.wait.side_effect = subprocess.TimeoutExpired(cmd="agy", timeout=2.0)

        with (
            patch("conductor_tools.process.subprocess.Popen", return_value=mock_proc),
            patch("conductor_tools.process.os.getpgid", return_value=3003),
            patch("conductor_tools.process.os.killpg") as mock_killpg,
        ):
            with self.assertRaises(ProcessExecutionError):
                run_agy_turn(prompt="slow", timeout=5.0)

        self.assertEqual(
            mock_killpg.call_args_list,
            [
                unittest.mock.call(3003, signal.SIGTERM),
                unittest.mock.call(3003, signal.SIGKILL),
            ],
        )
        mock_proc.stdout.close.assert_called_once()
        mock_proc.stderr.close.assert_called_once()

        # KeyboardInterrupt -> kills process group, closes pipes, and re-raises KeyboardInterrupt
        mock_proc_kb = MagicMock()
        mock_proc_kb.pid = 3004
        mock_proc_kb.communicate.side_effect = KeyboardInterrupt()
        mock_proc_kb.wait.return_value = -15

        with (
            patch("conductor_tools.process.subprocess.Popen", return_value=mock_proc_kb),
            patch("conductor_tools.process.os.getpgid", return_value=3004),
            patch("conductor_tools.process.os.killpg") as mock_killpg_kb,
        ):
            with self.assertRaises(KeyboardInterrupt):
                run_agy_turn(prompt="interrupted", timeout=5.0)

        mock_killpg_kb.assert_called_once_with(3004, signal.SIGTERM)
        mock_proc_kb.stdout.close.assert_called_once()
        mock_proc_kb.stderr.close.assert_called_once()

        # Popen OSError (e.g. missing agy binary) -> wrapped in ProcessExecutionError
        with patch(
            "conductor_tools.process.subprocess.Popen",
            side_effect=FileNotFoundError("agy not found"),
        ):
            with self.assertRaises(ProcessExecutionError) as ctx_err:
                run_agy_turn(prompt="missing binary", timeout=5.0)
        self.assertIn("agy not found", str(ctx_err.exception))

    def test_streaming_run_agy_turn_stream_json_ndjson(self) -> None:
        ndjson_lines = [
            json.dumps({
                "event": "init",
                "conversation_id": "conv-xyz",
                "init": {"model": DEFAULT_EXEC_MODEL},
            }) + "\n",
            json.dumps({
                "event": "step_update",
                "step_update": {
                    "step_type": "tool",
                    "state": "ACTIVE",
                    "tool_name": "run_command",
                    "tool_info": {"parameters": {"CommandLine": "pytest"}},
                },
            }) + "\n",
            json.dumps({
                "event": "step_update",
                "step_update": {
                    "step_type": "tool",
                    "state": "DONE",
                    "tool_name": "run_command",
                    "duration_seconds": 1.2,
                },
            }) + "\n",
            json.dumps({
                "event": "step_update",
                "step_update": {
                    "step_type": "agent_response",
                    "state": "DONE",
                    "step_index": 2,
                    "duration_seconds": 0.8,
                    "usage": {"total_tokens": 120},
                },
            }) + "\n",
            json.dumps({
                "event": "result",
                "result": {
                    "status": "DONE",
                    "duration_seconds": 2.0,
                    "num_turns": 1,
                    "response": "All done.",
                },
            }) + "\n",
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            log_file = Path(tmpdir) / "stream.log"
            stdout_buf = io.StringIO()
            logger = DualLogger(stdout_stream=stdout_buf, stderr_stream=io.StringIO())

            mock_proc = MagicMock()
            mock_proc.pid = 4001
            mock_proc.stdout = io.StringIO("".join(ndjson_lines))
            mock_proc.stderr = io.StringIO("stream stderr notice\n")
            mock_proc.wait.return_value = 0
            mock_proc.returncode = 0

            with patch("conductor_tools.process.subprocess.Popen", return_value=mock_proc) as mock_popen:
                rc, out, err = run_agy_turn(
                    prompt="Execute task",
                    mode="agent",
                    model=DEFAULT_EXEC_MODEL,
                    timeout=120.0,
                    log_file=log_file,
                    stream_config=TurnStreamConfig(stream=True, logger=logger, heartbeat_interval=0.0),
                )

            cmd = mock_popen.call_args.args[0]
            fmt_idx = cmd.index("--output-format")
            self.assertEqual(cmd[fmt_idx : fmt_idx + 2], ["--output-format", "stream-json"])
            self.assertLess(fmt_idx, cmd.index("--print"))

            self.assertEqual(rc, 0)
            self.assertEqual(out, "All done.")
            self.assertIn("stream stderr notice", err)

            terminal = stdout_buf.getvalue()
            self.assertIn("Turn started (pid=4001", terminal)
            self.assertIn("Session initialized", terminal)
            self.assertIn("-> tool: run_command", terminal)
            self.assertIn("<- tool: run_command done", terminal)
            self.assertIn("agent_response", terminal)
            self.assertIn("Turn finished", terminal)
            self.assertIn("All done.", terminal)
            self.assertIn("stream stderr notice", terminal)

            raw_log = log_file.read_text(encoding="utf-8")
            self.assertIn('"event": "init"', raw_log)
            self.assertIn('"event": "result"', raw_log)

            # Explicit output_format overrides auto-injected stream-json
            mock_proc2 = MagicMock()
            mock_proc2.pid = 4002
            mock_proc2.stdout = io.StringIO("plain text\n")
            mock_proc2.stderr = io.StringIO("")
            mock_proc2.wait.return_value = 0
            mock_proc2.returncode = 0

            with patch("conductor_tools.process.subprocess.Popen", return_value=mock_proc2) as mock_popen2:
                run_agy_turn(
                    prompt="Custom fmt",
                    output_format="json",
                    stream_config=TurnStreamConfig(stream=True, logger=logger, heartbeat_interval=0.0),
                )
            cmd2 = mock_popen2.call_args.args[0]
            fmt_idx2 = cmd2.index("--output-format")
            self.assertEqual(cmd2[fmt_idx2 : fmt_idx2 + 2], ["--output-format", "json"])

    def test_real_pipe_streaming_burst_and_live_heartbeat_and_stderr(self) -> None:
        # 1. Multi-line burst with zero stall
        burst_script = (
            "import sys\n"
            "for i in range(1, 21):\n"
            "    sys.stdout.write(f'burst line {i}\\n')\n"
            "sys.stdout.flush()\n"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            log_file = Path(tmpdir) / "burst.log"
            stdout_buf = io.StringIO()
            logger = DualLogger(stdout_stream=stdout_buf, stderr_stream=io.StringIO())

            with patch(
                "conductor_tools.process.build_agy_command",
                return_value=[sys.executable, "-c", burst_script],
            ):
                rc, out, err = run_agy_turn(
                    prompt="burst",
                    timeout=10.0,
                    log_file=log_file,
                    stream_config=TurnStreamConfig(stream=True, logger=logger, heartbeat_interval=0.0),
                )

            self.assertEqual(rc, 0)
            self.assertEqual(err, "")
            self.assertEqual(len(out.splitlines()), 20)
            self.assertIn("burst line 20", log_file.read_text(encoding="utf-8"))

        # 2. Early stderr, heartbeat during sleep, then result NDJSON event
        heartbeat_script = (
            "import json, sys, time\n"
            "sys.stderr.write('early stderr line\\n')\n"
            "sys.stderr.flush()\n"
            "time.sleep(0.16)\n"
            "sys.stdout.write(json.dumps({'event': 'result', 'result': {'status': 'DONE', 'response': 'Finished'}}) + '\\n')\n"
            "sys.stdout.flush()\n"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            log_file2 = Path(tmpdir) / "hb.log"
            stdout_buf2 = io.StringIO()
            logger2 = DualLogger(stdout_stream=stdout_buf2, stderr_stream=io.StringIO())

            with patch(
                "conductor_tools.process.build_agy_command",
                return_value=[sys.executable, "-c", heartbeat_script],
            ):
                rc2, out2, err2 = run_agy_turn(
                    prompt="heartbeat",
                    timeout=10.0,
                    log_file=log_file2,
                    stream_config=TurnStreamConfig(stream=True, logger=logger2, heartbeat_interval=0.05),
                )

            self.assertEqual(rc2, 0)
            self.assertEqual(out2, "Finished")
            self.assertIn("early stderr line", err2)
            terminal2 = stdout_buf2.getvalue()
            self.assertIn("Still running", terminal2)
            self.assertIn("early stderr line", terminal2)
            self.assertIn("Finished", terminal2)

    def test_late_stderr_after_stdout_eof_captured_promptly(self) -> None:
        r_err, w_err = os.pipe()
        stderr_reader = os.fdopen(r_err, "r", encoding="utf-8")

        proc = MagicMock()
        proc.pid = 4010
        proc.stdout = io.StringIO("stdout done\n")
        proc.stderr = stderr_reader
        proc.returncode = 0

        def wait_with_late_stderr(timeout=None):
            os.write(w_err, b"late stderr after stdout eof\n")
            os.close(w_err)
            return 0

        proc.wait.side_effect = wait_with_late_stderr

        with tempfile.TemporaryDirectory() as tmpdir:
            turn_log = Path(tmpdir) / "late-stderr.log"
            captured = io.StringIO()
            t0 = time.monotonic()
            with contextlib.redirect_stdout(captured):
                rc, out, err = _stream_agy_process(
                    proc=proc,
                    prompt="late stderr test",
                    mode="plan",
                    model=DEFAULT_PLAN_MODEL,
                    timeout=5.0,
                    effective_log_file=turn_log,
                    logger=None,
                    heartbeat_interval=0.0,
                )
            elapsed = time.monotonic() - t0

            self.assertLess(elapsed, 1.0)
            self.assertEqual(rc, 0)
            self.assertEqual(out, "stdout done\n")
            self.assertIn("late stderr after stdout eof", err)
            self.assertIn("late stderr after stdout eof", captured.getvalue())
            self.assertIn("late stderr after stdout eof", turn_log.read_text(encoding="utf-8"))

    def test_streaming_timeout_and_keyboard_interrupt_cleanup(self) -> None:
        # Timeout during proc.wait()
        proc_timeout = MagicMock()
        proc_timeout.pid = 4020
        proc_timeout.stdout = io.StringIO("partial\n")
        proc_timeout.stderr = io.StringIO("")
        proc_timeout.wait.side_effect = subprocess.TimeoutExpired(cmd="agy", timeout=1.0)

        with patch("conductor_tools.process._terminate_process_group") as mock_term:
            with self.assertRaises(ProcessExecutionError):
                _stream_agy_process(
                    proc=proc_timeout,
                    prompt="wait timeout",
                    mode="plan",
                    model=DEFAULT_PLAN_MODEL,
                    timeout=5.0,
                    effective_log_file=None,
                    logger=DualLogger(stdout_stream=io.StringIO(), stderr_stream=io.StringIO()),
                    heartbeat_interval=0.0,
                )
        mock_term.assert_called_once_with(4020, proc_timeout)

        # KeyboardInterrupt during streaming closes stdout, stderr, and log_handle
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = Path(tmpdir) / "kb.log"
            stdout_stream = MagicMock()
            stdout_stream.fileno.side_effect = io.UnsupportedOperation("mock")
            stdout_stream.readline.side_effect = KeyboardInterrupt()
            stderr_stream = MagicMock()
            stderr_stream.readline.return_value = ""

            proc_kb = MagicMock()
            proc_kb.pid = 4021
            proc_kb.stdout = stdout_stream
            proc_kb.stderr = stderr_stream

            opened_handles: list[io.TextIOBase] = []
            real_open_turn_log = streaming.open_turn_log

            def track_open_turn_log(path):
                fh = real_open_turn_log(path)
                if fh is not None:
                    opened_handles.append(fh)
                return fh

            with (
                patch("conductor_tools.process.open_turn_log", side_effect=track_open_turn_log),
                patch("conductor_tools.process._terminate_process_group") as mock_term_kb,
            ):
                with self.assertRaises(KeyboardInterrupt):
                    _stream_agy_process(
                        proc=proc_kb,
                        prompt="ctrl-c",
                        mode="plan",
                        model=DEFAULT_PLAN_MODEL,
                        timeout=10.0,
                        effective_log_file=log_path,
                        logger=DualLogger(stdout_stream=io.StringIO(), stderr_stream=io.StringIO()),
                        heartbeat_interval=0.0,
                    )

            mock_term_kb.assert_called_once_with(4021, proc_kb)
            stdout_stream.close.assert_called()
            stderr_stream.close.assert_called()
            self.assertEqual(len(opened_handles), 1)
            self.assertTrue(opened_handles[0].closed)


class TestResolveModelConfig(unittest.TestCase):
    """Verify 5-tier model configuration precedence (`CLI role > env role > family override > profile roles > profile family`)."""

    def test_tier5_builtin_fallback(self) -> None:
        cfg = resolve_model_config(args=None, env={}, profile=None)
        self.assertEqual(
            cfg,
            {
                "family": "gemini-helium",
                "plan": "gemini-helium-high",
                "exec": "gemini-helium-high",
                "repair": "gemini-helium-high",
                "checkpoint": "gemini-helium-medium",
                "review": "gemini-helium-xhigh",
            },
        )

    def test_tier4_and_tier5_repo_profile_heterogeneous_roles_and_efforts(self) -> None:
        custom_profile = RepoProfile(
            models=ModelsProfile(
                family="gemini-helium",
                roles={
                    "plan": "gemini-4-neon",
                    "repair": "gemini-4-neon",
                    "review": "gemini-4-carbon",
                },
                efforts={
                    "plan": "high",
                    "exec": "high",
                    "repair": "high",
                    "checkpoint": "medium",
                    "review": "medium",
                },
            )
        )
        cfg = resolve_model_config(args=None, env={}, profile=custom_profile)
        self.assertEqual(
            cfg,
            {
                "family": "gemini-helium",
                "plan": "gemini-4-neon-high",
                "exec": "gemini-helium-high",
                "repair": "gemini-4-neon-high",
                "checkpoint": "gemini-helium-medium",
                "review": "gemini-4-carbon-medium",
            },
        )

        partial_profile = RepoProfile(
            models=ModelsProfile(
                family="acme-lite",
                efforts={"checkpoint": "low"},
            )
        )
        partial_cfg = resolve_model_config(args=None, env={}, profile=partial_profile)
        self.assertEqual(
            partial_cfg,
            {
                "family": "acme-lite",
                "plan": "acme-lite-high",
                "exec": "acme-lite-high",
                "repair": "acme-lite-high",
                "checkpoint": "acme-lite-low",
                "review": "acme-lite-xhigh",
            },
        )

    def test_tier3_env_family_and_cli_family_override_profile_roles(self) -> None:
        profile = RepoProfile(
            models=ModelsProfile(
                family="acme-pro",
                roles={
                    "plan": "gemini-4-neon",
                    "repair": "gemini-4-neon",
                    "review": "gemini-4-carbon",
                },
                efforts={
                    "plan": "xhigh",
                    "exec": "high",
                    "repair": "high",
                    "checkpoint": "low",
                    "review": "medium",
                },
            )
        )
        env_cfg = resolve_model_config(
            args=None,
            env={"CONDUCTOR_MODEL_FAMILY": "env-family"},
            profile=profile,
        )
        self.assertEqual(
            env_cfg,
            {
                "family": "env-family",
                "plan": "env-family-xhigh",
                "exec": "env-family-high",
                "repair": "env-family-high",
                "checkpoint": "env-family-low",
                "review": "env-family-medium",
            },
        )

        cli_cfg = resolve_model_config(
            args=types.SimpleNamespace(model_family="gemini-4.5-pro"),
            env={"CONDUCTOR_MODEL_FAMILY": "env-family"},
            profile=profile,
        )
        self.assertEqual(
            cli_cfg,
            {
                "family": "gemini-4.5-pro",
                "plan": "gemini-4.5-pro-xhigh",
                "exec": "gemini-4.5-pro-high",
                "repair": "gemini-4.5-pro-high",
                "checkpoint": "gemini-4.5-pro-low",
                "review": "gemini-4.5-pro-medium",
            },
        )

    def test_tier2_per_role_env_vars_and_tier1_cli_flags(self) -> None:
        env = {
            "CONDUCTOR_MODEL_FAMILY": "family-env",
            "CONDUCTOR_EXEC_MODEL": "custom-exec",
            "CONDUCTOR_REPAIR_MODEL": "custom-repair",
            "CONDUCTOR_CHECKPOINT_MODEL": "custom-cp",
        }
        tier2_cfg = resolve_model_config(args=None, env=env, profile=None)
        self.assertEqual(
            tier2_cfg,
            {
                "family": "family-env",
                "plan": "family-env-high",
                "exec": "custom-exec",
                "repair": "custom-repair",
                "checkpoint": "custom-cp",
                "review": "family-env-xhigh",
            },
        )

        args = types.SimpleNamespace(
            model_family="family-cli",
            plan_model="cli-plan",
            exec_model="cli-exec",
            repair_model="cli-repair",
            checkpoint_model="cli-cp",
            review_model="cli-review",
        )
        tier1_cfg = resolve_model_config(args=args, env=env, profile=None)
        self.assertEqual(
            tier1_cfg,
            {
                "family": "family-cli",
                "plan": "cli-plan",
                "exec": "cli-exec",
                "repair": "cli-repair",
                "checkpoint": "cli-cp",
                "review": "cli-review",
            },
        )

    def test_whitespace_fallthrough_and_os_environ_default(self) -> None:
        profile = RepoProfile(models=ModelsProfile(family="profile-fam"))
        args = types.SimpleNamespace(
            model_family="   ",
            plan_model="",
            exec_model="  ",
            repair_model=" ",
            checkpoint_model=None,
            review_model="cli-review",
        )
        env = {
            "CONDUCTOR_MODEL_FAMILY": "  ",
            "CONDUCTOR_PLAN_MODEL": "",
            "CONDUCTOR_EXEC_MODEL": "   ",
            "CONDUCTOR_REPAIR_MODEL": "",
        }
        cfg = resolve_model_config(args=args, env=env, profile=profile)
        self.assertEqual(
            cfg,
            {
                "family": "profile-fam",
                "plan": "profile-fam-high",
                "exec": "profile-fam-high",
                "repair": "profile-fam-high",
                "checkpoint": "profile-fam-medium",
                "review": "cli-review",
            },
        )

        with patch.dict(os.environ, {"CONDUCTOR_MODEL_FAMILY": "env-family"}, clear=True):
            os_env_cfg = resolve_model_config(args=None, env=None, profile=None)
        self.assertEqual(os_env_cfg["family"], "env-family")
        self.assertEqual(os_env_cfg["plan"], "env-family-high")
        self.assertEqual(os_env_cfg["repair"], "env-family-high")
        self.assertEqual(os_env_cfg["checkpoint"], "env-family-medium")
        self.assertEqual(os_env_cfg["review"], "env-family-xhigh")


if __name__ == "__main__":
    unittest.main()
