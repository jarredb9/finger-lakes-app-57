"""Unit tests for `conductor_tools.streaming` logging, NDJSON tracking, and brain snapshotting."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import unittest
from unittest.mock import patch

from conductor_tools import models
import conductor_tools.streaming as streaming
from conductor_tools.streaming import (
    BRAIN_DIR_ENV_VAR,
    DEFAULT_BRAIN_DIR,
    DEFAULT_HEARTBEAT_INTERVAL,
    DualLogger,
    TurnStreamConfig,
    _AGY_TELEMETRY_LINE_RE,
    _STDOUT_LOCK,
    _StreamJsonTracker,
    _TurnOutputSink,
    capture_conversation_id,
    extract_conversation_id_from_log,
    format_duration,
    open_turn_log,
    resolve_brain_dir,
    snapshot_brain_dirs,
    summarize_tool_params,
)


class TestStreamingModuleContract(unittest.TestCase):
    """Verify model reuse, constants, and synchronization primitives exported by streaming."""

    def test_reuses_models_turn_stream_config_without_redeclaration(self) -> None:
        self.assertIs(streaming.TurnStreamConfig, models.TurnStreamConfig)
        self.assertIs(TurnStreamConfig, models.TurnStreamConfig)
        cfg = TurnStreamConfig()
        self.assertEqual(DEFAULT_HEARTBEAT_INTERVAL, 30.0)
        self.assertEqual(cfg.heartbeat_interval, DEFAULT_HEARTBEAT_INTERVAL)

    def test_constants_and_stdout_lock_contract(self) -> None:
        self.assertEqual(BRAIN_DIR_ENV_VAR, "CONDUCTOR_BRAIN_DIR")
        self.assertEqual(
            DEFAULT_BRAIN_DIR,
            Path.home() / ".gemini" / "antigravity-cli" / "brain",
        )
        self.assertIsInstance(_AGY_TELEMETRY_LINE_RE, re.Pattern)
        self.assertIsNotNone(_AGY_TELEMETRY_LINE_RE.match("[12:34:56] [agy] hello\n"))
        self.assertIsNotNone(_AGY_TELEMETRY_LINE_RE.match("[12:34:56] [agy:stderr] warn\n"))
        self.assertIsNone(_AGY_TELEMETRY_LINE_RE.match("plain assistant prose\n"))

        self.assertTrue(_STDOUT_LOCK.acquire(blocking=False))
        _STDOUT_LOCK.release()
        with _STDOUT_LOCK:
            pass


class TestFormattingAndLogHelpers(unittest.TestCase):
    """Verify duration formatting, tool parameter summarization, and turn log opening."""

    def test_format_duration_clamps_and_formats_ranges(self) -> None:
        cases = [
            (-3.5, "0s"),
            (0.0, "0s"),
            (45.9, "45s"),
            (60, "1m00s"),
            (125, "2m05s"),
            (3600, "1h00m00s"),
            (7389, "2h03m09s"),
        ]
        for seconds, expected in cases:
            with self.subTest(seconds=seconds):
                self.assertEqual(format_duration(seconds), expected)

    def test_summarize_tool_params_priority_fallback_whitespace_and_truncation(self) -> None:
        self.assertEqual(summarize_tool_params(None), "")
        self.assertEqual(summarize_tool_params(["a", "b"]), "")
        self.assertEqual(summarize_tool_params({}), "")

        # Priority order respected and None values skipped
        self.assertEqual(
            summarize_tool_params(
                {
                    "CommandLine": None,
                    "Path": "/tmp/demo.py",
                    "Query": "ignored",
                }
            ),
            "/tmp/demo.py",
        )
        self.assertEqual(
            summarize_tool_params(
                {
                    "toolSummary": "low priority",
                    "CommandLine": "python3 -m unittest",
                }
            ),
            "python3 -m unittest",
        )

        # Fallback to first scalar when no priority key matches
        self.assertEqual(
            summarize_tool_params({"nested": {"k": "v"}, "items": [1], "flag": True}),
            "True",
        )
        self.assertEqual(
            summarize_tool_params({"nested": {"k": "v"}, "items": [1], "empty": None}),
            "",
        )

        # Collapses internal whitespace and trims outer whitespace
        self.assertEqual(
            summarize_tool_params({"Query": "  hello\n\tworld   from   test  "}),
            "hello world from test",
        )

        # Truncation at default (72) and custom max_len
        long_text = "x" * 100
        default_summary = summarize_tool_params({"CommandLine": long_text})
        self.assertEqual(len(default_summary), 72)
        self.assertTrue(default_summary.endswith("..."))
        self.assertEqual(default_summary, ("x" * 69) + "...")

        short_summary = summarize_tool_params(
            {"CommandLine": "abcdefghijklmnopqrstuvwxyz"}, max_len=20
        )
        self.assertEqual(short_summary, "abcdefghijklmnopq...")
        self.assertEqual(len(short_summary), 20)

    def test_open_turn_log_handles_none_creates_parents_appends_and_swallows_oserror(self) -> None:
        self.assertIsNone(open_turn_log(None))

        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = Path(tmpdir) / "nested" / "logs" / "turn.log"
            handle = open_turn_log(log_path)
            self.assertIsNotNone(handle)
            assert handle is not None
            try:
                handle.write("line 1\n")
                handle.flush()
            finally:
                handle.close()

            handle2 = open_turn_log(str(log_path))
            self.assertIsNotNone(handle2)
            assert handle2 is not None
            try:
                handle2.write("line 2\n")
                handle2.flush()
            finally:
                handle2.close()

            self.assertEqual(log_path.read_text(encoding="utf-8"), "line 1\nline 2\n")

            # Passing an existing directory triggers OSError and must return None
            self.assertIsNone(open_turn_log(Path(tmpdir)))


class TestDualLogger(unittest.TestCase):
    """Verify DualLogger formatting, stream/file teeing, resilience, and thread safety."""

    def test_format_status_and_log_status_tee_to_stdout_and_file(self) -> None:
        formatted = DualLogger.format_status("Starting phase")
        self.assertRegex(
            formatted,
            r"^\[conductor-auto\] \[\d{2}:\d{2}:\d{2}\] Starting phase\n$",
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            log_file = Path(tmpdir) / "logs" / "conductor-auto.log"
            out_buf = io.StringIO()
            err_buf = io.StringIO()
            logger = DualLogger(log_file=log_file, stdout_stream=out_buf, stderr_stream=err_buf)

            logger.log_status("Starting phase")

            out_text = out_buf.getvalue()
            file_text = log_file.read_text(encoding="utf-8")
            self.assertRegex(
                out_text,
                r"^\[conductor-auto\] \[\d{2}:\d{2}:\d{2}\] Starting phase\n$",
            )
            self.assertEqual(file_text, out_text)
            self.assertEqual(err_buf.getvalue(), "")

    def test_log_banner_and_log_error_routing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            log_file = Path(tmpdir) / "runner.log"
            out_buf = io.StringIO()
            err_buf = io.StringIO()
            logger = DualLogger(log_file=log_file, stdout_stream=out_buf, stderr_stream=err_buf)

            logger.log_banner("Phase 5 Task 1", "Model: demo-model")
            out_with_sub = out_buf.getvalue()
            self.assertIn("=" * 72, out_with_sub)
            self.assertRegex(out_with_sub, r"\[\d{2}:\d{2}:\d{2}\] Phase 5 Task 1")
            self.assertIn("  Model: demo-model\n", out_with_sub)
            self.assertEqual(log_file.read_text(encoding="utf-8"), out_with_sub)

            out_buf.truncate(0)
            out_buf.seek(0)
            logger.log_banner("No Subtitle Banner")
            out_no_sub = out_buf.getvalue()
            self.assertEqual(out_no_sub.count("=" * 72), 2)
            self.assertRegex(out_no_sub, r"\[\d{2}:\d{2}:\d{2}\] No Subtitle Banner")
            # Only blank line + top border + title + bottom border
            non_empty_lines = [ln for ln in out_no_sub.splitlines() if ln.strip()]
            self.assertEqual(len(non_empty_lines), 3)

            out_before_err = out_buf.getvalue()
            logger.log_error("Something went wrong")
            err_text = err_buf.getvalue()
            self.assertRegex(
                err_text,
                r"^\[conductor-auto\] \[\d{2}:\d{2}:\d{2}\] ERROR: Something went wrong\n$",
            )
            self.assertEqual(out_buf.getvalue(), out_before_err)
            self.assertTrue(log_file.read_text(encoding="utf-8").endswith(err_text))

    def test_write_raw_and_dynamic_log_file_and_std_streams(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            log_file = Path(tmpdir) / "raw.log"
            out_buf = io.StringIO()
            logger = DualLogger(log_file=log_file, stdout_stream=out_buf)

            logger.write_raw("secret-file-only\n", to_stdout=False)
            self.assertEqual(out_buf.getvalue(), "")
            self.assertEqual(log_file.read_text(encoding="utf-8"), "secret-file-only\n")

            logger.write_raw("visible-both\n", to_stdout=True)
            self.assertEqual(out_buf.getvalue(), "visible-both\n")
            self.assertEqual(
                log_file.read_text(encoding="utf-8"),
                "secret-file-only\nvisible-both\n",
            )

            # log_file=None writes cleanly without touching disk; setting later appends
            mem_out = io.StringIO()
            late_logger = DualLogger(log_file=None, stdout_stream=mem_out)
            late_logger.log_status("before file")
            self.assertIn("before file", mem_out.getvalue())

            late_path = Path(tmpdir) / "late.log"
            late_logger.log_file = late_path
            late_logger.log_status("after file")
            self.assertTrue(late_path.exists())
            late_contents = late_path.read_text(encoding="utf-8")
            self.assertNotIn("before file", late_contents)
            self.assertIn("after file", late_contents)

        # Omitting stdout_stream / stderr_stream resolves sys.stdout / sys.stderr dynamically
        dyn_logger = DualLogger(log_file=None)
        captured_out = io.StringIO()
        captured_err = io.StringIO()
        with contextlib.redirect_stdout(captured_out), contextlib.redirect_stderr(captured_err):
            dyn_logger.log_status("dynamic stdout")
            dyn_logger.log_error("dynamic stderr")
        self.assertIn("dynamic stdout", captured_out.getvalue())
        self.assertIn("ERROR: dynamic stderr", captured_err.getvalue())

    def test_oserror_resilience_and_multithreaded_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            # Pointing log_file at an existing directory triggers OSError on open()
            out_buf = io.StringIO()
            err_buf = io.StringIO()
            bad_logger = DualLogger(
                log_file=Path(tmpdir),
                stdout_stream=out_buf,
                stderr_stream=err_buf,
            )
            bad_logger.log_status("still visible")
            bad_logger.log_error("still reported")
            bad_logger.write_raw("raw visible\n", to_stdout=True)
            self.assertIn("still visible", out_buf.getvalue())
            self.assertIn("raw visible\n", out_buf.getvalue())
            self.assertIn("ERROR: still reported", err_buf.getvalue())

            # Multithreaded writes retain every line in both buffer and log file
            good_log = Path(tmpdir) / "concurrent.log"
            conc_out = io.StringIO()
            conc_logger = DualLogger(log_file=good_log, stdout_stream=conc_out)
            errors: list[BaseException] = []

            def worker(idx: int) -> None:
                try:
                    for j in range(10):
                        conc_logger.log_status(f"worker-{idx}-status-{j}")
                        conc_logger.write_raw(f"worker-{idx}-raw-{j}\n", to_stdout=True)
                except BaseException as exc:  # pragma: no cover - defensive capture
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(errors, [])
            out_text = conc_out.getvalue()
            file_text = good_log.read_text(encoding="utf-8")
            for idx in range(4):
                for j in range(10):
                    self.assertIn(f"worker-{idx}-status-{j}", out_text)
                    self.assertIn(f"worker-{idx}-status-{j}", file_text)
                    self.assertIn(f"worker-{idx}-raw-{j}\n", out_text)
                    self.assertIn(f"worker-{idx}-raw-{j}\n", file_text)


class TestStreamJsonTracker(unittest.TestCase):
    """Verify incremental NDJSON parsing, activity tracking, and clean stdout extraction."""

    def test_plain_text_and_non_protocol_lines_pass_through(self) -> None:
        tracker = _StreamJsonTracker()
        inputs = [
            "plain text line\n",
            "{broken json\n",
            "[1, 2, 3]\n",
            '"just a string"\n',
            json.dumps({"event": "unknown_event", "value": 1}) + "\n",
        ]
        for line in inputs:
            self.assertEqual(tracker.process_line(line), [line])
        self.assertFalse(tracker.saw_stream_json)
        raw = "".join(inputs)
        self.assertEqual(tracker.get_clean_stdout(raw), raw)

    def test_init_event_captures_id_and_deduplicates(self) -> None:
        tracker = _StreamJsonTracker()
        init_line = json.dumps(
            {
                "event": "init",
                "conversation_id": "conv-123",
                "init": {"model": "demo-model-1"},
            }
        ) + "\n"
        out = tracker.process_line(init_line)
        self.assertTrue(tracker.saw_stream_json)
        self.assertEqual(tracker.conversation_id, "conv-123")
        self.assertEqual(tracker.last_activity, "initialized")
        self.assertEqual(len(out), 1)
        self.assertRegex(
            out[0],
            r"^\[\d{2}:\d{2}:\d{2}\] \[agy\] Session initialized "
            r"\(conversation: conv-123, model: demo-model-1\)\n$",
        )

        # Duplicate init returns []
        self.assertEqual(tracker.process_line(init_line), [])

        # Missing conversation_id or non-dict init renders "unknown"
        tracker2 = _StreamJsonTracker()
        out2 = tracker2.process_line(json.dumps({"event": "init", "init": "not-a-dict"}) + "\n")
        self.assertEqual(len(out2), 1)
        self.assertIn("conversation: unknown, model: unknown", out2[0])

    def test_step_update_tool_events(self) -> None:
        tracker = _StreamJsonTracker()

        # ACTIVE with step_update.tool_name and parameters
        active_with_params = json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "step_type": "tool",
                    "state": "ACTIVE",
                    "tool_name": "run_command",
                    "tool_info": {"parameters": {"CommandLine": "pytest -q"}},
                },
            }
        ) + "\n"
        out = tracker.process_line(active_with_params)
        self.assertEqual(tracker.last_activity, "tool:run_command")
        self.assertEqual(len(out), 1)
        self.assertRegex(
            out[0],
            r"^\[\d{2}:\d{2}:\d{2}\] \[agy\] -> tool: run_command \(pytest -q\)\n$",
        )

        # ACTIVE falling back to tool_info.name without parameters (no parens)
        active_fallback = json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "step_type": "tool",
                    "state": "ACTIVE",
                    "tool_info": {"name": "read_file"},
                },
            }
        ) + "\n"
        out = tracker.process_line(active_fallback)
        self.assertEqual(tracker.last_activity, "tool:read_file")
        self.assertRegex(out[0], r"^\[\d{2}:\d{2}:\d{2}\] \[agy\] -> tool: read_file\n$")

        # ACTIVE falling back to "tool" when both names absent
        active_default = json.dumps(
            {
                "event": "step_update",
                "step_update": {"step_type": "tool", "state": "ACTIVE"},
            }
        ) + "\n"
        out = tracker.process_line(active_default)
        self.assertEqual(tracker.last_activity, "tool:tool")
        self.assertRegex(out[0], r"^\[\d{2}:\d{2}:\d{2}\] \[agy\] -> tool: tool\n$")

        # DONE with duration_seconds
        done_with_dur = json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "step_type": "tool",
                    "state": "DONE",
                    "tool_name": "run_command",
                    "duration_seconds": 1.44,
                },
            }
        ) + "\n"
        out = tracker.process_line(done_with_dur)
        self.assertEqual(tracker.last_activity, "tool:run_command:done")
        self.assertRegex(
            out[0],
            r"^\[\d{2}:\d{2}:\d{2}\] \[agy\] <- tool: run_command done \(1\.4s\)\n$",
        )

        # DONE without duration_seconds
        done_no_dur = json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "step_type": "tool",
                    "state": "DONE",
                    "tool_name": "read_file",
                },
            }
        ) + "\n"
        out = tracker.process_line(done_no_dur)
        self.assertRegex(out[0], r"^\[\d{2}:\d{2}:\d{2}\] \[agy\] <- tool: read_file done\n$")

        # Unknown tool state or non-dict step_update returns []
        self.assertEqual(
            tracker.process_line(
                json.dumps(
                    {
                        "event": "step_update",
                        "step_update": {"step_type": "tool", "state": "QUEUED"},
                    }
                )
                + "\n"
            ),
            [],
        )
        self.assertEqual(
            tracker.process_line(json.dumps({"event": "step_update", "step_update": "bad"}) + "\n"),
            [],
        )

    def test_step_update_agent_response_and_other_step_types(self) -> None:
        tracker = _StreamJsonTracker()

        # ACTIVE accumulates delta, sets last_activity="responding", returns []
        self.assertEqual(
            tracker.process_line(
                json.dumps(
                    {
                        "event": "step_update",
                        "step_update": {
                            "step_type": "agent_response",
                            "state": "ACTIVE",
                            "text_delta": "Hello ",
                        },
                    }
                )
                + "\n"
            ),
            [],
        )
        self.assertEqual(tracker.last_activity, "responding")

        # DONE with step_index, duration, tokens, and final text_delta
        out = tracker.process_line(
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {
                        "step_type": "agent_response",
                        "state": "DONE",
                        "step_index": 3,
                        "text_delta": "world!",
                        "duration_seconds": 2.34,
                        "usage": {"total_tokens": 512},
                    },
                }
            )
            + "\n"
        )
        self.assertEqual(tracker.last_activity, "responded")
        self.assertEqual(tracker.text_deltas, ["Hello ", "world!"])
        self.assertEqual(len(out), 1)
        self.assertRegex(
            out[0],
            r"^\[\d{2}:\d{2}:\d{2}\] \[agy\] step 3: agent_response \(2\.3s, 512 tokens\)\n$",
        )

        # DONE with step_index=None uses "step:"
        out_no_idx = tracker.process_line(
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {
                        "step_type": "agent_response",
                        "state": "DONE",
                        "duration_seconds": 0.5,
                    },
                }
            )
            + "\n"
        )
        self.assertRegex(
            out_no_idx[0],
            r"^\[\d{2}:\d{2}:\d{2}\] \[agy\] step: agent_response \(0\.5s\)\n$",
        )

        # DONE with neither duration nor tokens returns []
        self.assertEqual(
            tracker.process_line(
                json.dumps(
                    {
                        "event": "step_update",
                        "step_update": {
                            "step_type": "agent_response",
                            "state": "DONE",
                        },
                    }
                )
                + "\n"
            ),
            [],
        )

        # Other step_type with state="DONE" updates last_activity and returns []
        self.assertEqual(
            tracker.process_line(
                json.dumps(
                    {
                        "event": "step_update",
                        "step_update": {"step_type": "thinking", "state": "DONE"},
                    }
                )
                + "\n"
            ),
            [],
        )
        self.assertEqual(tracker.last_activity, "thinking")

    def test_result_and_error_events(self) -> None:
        # Captures conversation_id from result when init was absent
        tracker = _StreamJsonTracker()
        out = tracker.process_line(
            json.dumps(
                {
                    "event": "result",
                    "result": {
                        "conversation_id": "conv-from-result",
                        "status": "SUCCESS",
                        "duration_seconds": 4.2,
                        "num_turns": 2,
                        "usage": {"total_tokens": 1200},
                        "response": "All done",
                    },
                }
            )
            + "\n"
        )
        self.assertEqual(tracker.conversation_id, "conv-from-result")
        self.assertEqual(tracker.last_activity, "finished:SUCCESS")
        self.assertEqual(tracker.final_response, "All done")
        self.assertEqual(len(out), 2)
        self.assertRegex(
            out[0],
            r"^\[\d{2}:\d{2}:\d{2}\] \[agy\] Turn finished "
            r"\(SUCCESS, 4\.2s, turns=2, tokens=1200\)\n$",
        )
        self.assertEqual(out[1], "All done\n")

        # Top-level conversation_id fallback on result when nested key absent
        tracker_top = _StreamJsonTracker()
        out_top = tracker_top.process_line(
            json.dumps(
                {
                    "event": "result",
                    "conversation_id": "conv-top-level",
                    "result": {"status": "DONE", "response": ""},
                }
            )
            + "\n"
        )
        self.assertEqual(tracker_top.conversation_id, "conv-top-level")
        self.assertEqual(len(out_top), 1)
        self.assertEqual(tracker_top.final_response, "")

        # Does not overwrite conversation_id already captured by init
        tracker_init = _StreamJsonTracker()
        tracker_init.process_line(
            json.dumps({"event": "init", "conversation_id": "conv-init"}) + "\n"
        )
        tracker_init.process_line(
            json.dumps(
                {
                    "event": "result",
                    "result": {"conversation_id": "conv-later", "status": "DONE"},
                }
            )
            + "\n"
        )
        self.assertEqual(tracker_init.conversation_id, "conv-init")

        # Non-dict result returns []
        self.assertEqual(
            tracker_init.process_line(json.dumps({"event": "result", "result": "bad"}) + "\n"),
            [],
        )

        # Error event extraction order: message -> error -> raw stripped JSON
        err_tracker = _StreamJsonTracker()
        out_msg = err_tracker.process_line(
            json.dumps({"event": "error", "message": "boom msg", "error": "boom err"}) + "\n"
        )
        self.assertEqual(err_tracker.last_activity, "error")
        self.assertRegex(out_msg[0], r"^\[\d{2}:\d{2}:\d{2}\] \[agy\] error: boom msg\n$")

        out_err = err_tracker.process_line(
            json.dumps({"event": "error", "error": "boom err"}) + "\n"
        )
        self.assertRegex(out_err[0], r"^\[\d{2}:\d{2}:\d{2}\] \[agy\] error: boom err\n$")

        raw_err = json.dumps({"event": "error"})
        out_raw = err_tracker.process_line(raw_err + "\n")
        self.assertRegex(
            out_raw[0],
            rf"^\[\d{{2}}:\d{{2}}:\d{{2}}\] \[agy\] error: {re.escape(raw_err)}\n$",
        )

    def test_get_clean_stdout_precedence(self) -> None:
        # 1. Non-stream-json -> raw_stdout
        t1 = _StreamJsonTracker()
        self.assertEqual(t1.get_clean_stdout("raw output"), "raw output")

        # 2. Non-empty final_response preferred over text_deltas
        t2 = _StreamJsonTracker()
        t2.process_line(
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {
                        "step_type": "agent_response",
                        "state": "ACTIVE",
                        "text_delta": "partial",
                    },
                }
            )
            + "\n"
        )
        t2.process_line(
            json.dumps({"event": "result", "result": {"response": "final text"}}) + "\n"
        )
        self.assertEqual(t2.get_clean_stdout("raw"), "final text")

        # 3. Empty result.response == "" with text_deltas -> joined deltas
        t3 = _StreamJsonTracker()
        t3.process_line(
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {
                        "step_type": "agent_response",
                        "state": "ACTIVE",
                        "text_delta": "chunk-1 ",
                    },
                }
            )
            + "\n"
        )
        t3.process_line(
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {
                        "step_type": "agent_response",
                        "state": "DONE",
                        "text_delta": "chunk-2",
                    },
                }
            )
            + "\n"
        )
        t3.process_line(json.dumps({"event": "result", "result": {"response": ""}}) + "\n")
        self.assertEqual(t3.get_clean_stdout("raw"), "chunk-1 chunk-2")

        # 4. Empty result.response == "" with no text_deltas -> ""
        t4 = _StreamJsonTracker()
        t4.process_line(json.dumps({"event": "result", "result": {"response": ""}}) + "\n")
        self.assertEqual(t4.get_clean_stdout("raw"), "")

        # 5. Truncated stream (saw_stream_json=True, final_response is None, no deltas) -> raw_stdout
        t5 = _StreamJsonTracker()
        t5.process_line(json.dumps({"event": "init", "conversation_id": "c-1"}) + "\n")
        self.assertEqual(t5.get_clean_stdout("raw ndjson"), "raw ndjson")


class TestTurnOutputSink(unittest.TestCase):
    """Verify thread-safe turn output routing across log handle, DualLogger, and stdout."""

    def test_stdout_telemetry_vs_prose_routing_with_dual_logger(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runner_log = Path(tmpdir) / "conductor-auto.log"
            out_buf = io.StringIO()
            turn_log_buf = io.StringIO()
            logger = DualLogger(log_file=runner_log, stdout_stream=out_buf)
            tracker = _StreamJsonTracker()
            sink = _TurnOutputSink(log_handle=turn_log_buf, logger=logger, tracker=tracker)

            stdout_chunks: list[str] = []
            init_ndjson = json.dumps(
                {"event": "init", "conversation_id": "c-9", "init": {"model": "m-1"}}
            ) + "\n"
            tool_ndjson = json.dumps(
                {
                    "event": "step_update",
                    "step_update": {
                        "step_type": "tool",
                        "state": "ACTIVE",
                        "tool_name": "read_file",
                    },
                }
            ) + "\n"
            result_ndjson = json.dumps(
                {
                    "event": "result",
                    "result": {"status": "DONE", "response": "Assistant prose answer"},
                }
            ) + "\n"
            plain_line = "Plain stdout line\n"

            for line in (init_ndjson, tool_ndjson, result_ndjson, plain_line):
                sink.emit_stdout_line(line, stdout_chunks)

            self.assertEqual(stdout_chunks, [init_ndjson, tool_ndjson, result_ndjson, plain_line])
            self.assertEqual(turn_log_buf.getvalue(), "".join(stdout_chunks))

            terminal_out = out_buf.getvalue()
            runner_text = runner_log.read_text(encoding="utf-8")

            # Telemetry lines appear in both terminal and runner log
            self.assertIn("[agy] Session initialized", terminal_out)
            self.assertIn("[agy] -> tool: read_file", terminal_out)
            self.assertIn("[agy] Turn finished (DONE)", terminal_out)
            self.assertIn("[agy] Session initialized", runner_text)
            self.assertIn("[agy] -> tool: read_file", runner_text)
            self.assertIn("[agy] Turn finished (DONE)", runner_text)

            # Non-telemetry prose appears in terminal but NOT duplicated into runner log
            self.assertIn("Assistant prose answer\n", terminal_out)
            self.assertIn("Plain stdout line\n", terminal_out)
            self.assertNotIn("Assistant prose answer", runner_text)
            self.assertNotIn("Plain stdout line", runner_text)

    def test_stderr_routing_and_empty_line_suppression(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runner_log = Path(tmpdir) / "conductor-auto.log"
            out_buf = io.StringIO()
            turn_log_buf = io.StringIO()
            logger = DualLogger(log_file=runner_log, stdout_stream=out_buf)
            sink = _TurnOutputSink(
                log_handle=turn_log_buf,
                logger=logger,
                tracker=_StreamJsonTracker(),
            )

            stderr_chunks: list[str] = []
            sink.emit_stderr_line("warning: slow network\n", stderr_chunks)
            sink.emit_stderr_line("\n", stderr_chunks)
            sink.emit_stderr_line("\r\n", stderr_chunks)

            self.assertEqual(stderr_chunks, ["warning: slow network\n", "\n", "\r\n"])
            self.assertEqual(
                turn_log_buf.getvalue(),
                "[STDERR] warning: slow network\n[STDERR] \n[STDERR] \r\n",
            )

            terminal_out = out_buf.getvalue()
            runner_text = runner_log.read_text(encoding="utf-8")
            self.assertRegex(
                terminal_out,
                r"^\[\d{2}:\d{2}:\d{2}\] \[agy:stderr\] warning: slow network\n$",
            )
            self.assertEqual(runner_text, terminal_out)

    def test_emit_heartbeat_with_and_without_logger_and_null_handles(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runner_log = Path(tmpdir) / "conductor-auto.log"
            out_buf = io.StringIO()
            logger = DualLogger(log_file=runner_log, stdout_stream=out_buf)
            tracker = _StreamJsonTracker()
            tracker.last_activity = "tool:run_command"
            sink = _TurnOutputSink(log_handle=None, logger=logger, tracker=tracker)

            sink.emit_heartbeat(pid=1234, elapsed=125.0, timeout=900.0)
            expected_re = (
                r"^\[conductor-auto\] \[\d{2}:\d{2}:\d{2}\] "
                r"Still running \(pid=1234, elapsed=2m05s/15m00s, state=tool:run_command\)\n$"
            )
            self.assertRegex(out_buf.getvalue(), expected_re)
            self.assertEqual(runner_log.read_text(encoding="utf-8"), out_buf.getvalue())

        # Null-safe handles: log_handle=None and logger=None write to sys.stdout cleanly
        null_tracker = _StreamJsonTracker()
        null_sink = _TurnOutputSink(log_handle=None, logger=None, tracker=null_tracker)
        captured = io.StringIO()
        stdout_chunks: list[str] = []
        stderr_chunks: list[str] = []
        with contextlib.redirect_stdout(captured):
            null_sink.write_log("ignored\n")
            null_sink.emit_stdout_line("hello\n", stdout_chunks)
            null_sink.emit_stderr_line("err msg\n", stderr_chunks)
            null_sink.emit_heartbeat(pid=42, elapsed=60.0, timeout=120.0)

        self.assertEqual(stdout_chunks, ["hello\n"])
        self.assertEqual(stderr_chunks, ["err msg\n"])
        out_text = captured.getvalue()
        self.assertIn("hello\n", out_text)
        self.assertIn("[agy:stderr] err msg\n", out_text)
        self.assertRegex(
            out_text,
            r"\[conductor-auto\] \[\d{2}:\d{2}:\d{2}\] "
            r"Still running \(pid=42, elapsed=1m00s/2m00s, state=starting\)\n",
        )


class TestExtractConversationIdFromLog(unittest.TestCase):
    """Verify NDJSON conversation_id extraction from turn log files."""

    def test_returns_none_for_missing_invalid_or_plain_logs(self) -> None:
        self.assertIsNone(extract_conversation_id_from_log(None))

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            self.assertIsNone(extract_conversation_id_from_log(tmp / "nonexistent.log"))
            self.assertIsNone(extract_conversation_id_from_log(tmp))

            plain = tmp / "plain.log"
            plain.write_text("hello world\nno json here\n", encoding="utf-8")
            self.assertIsNone(extract_conversation_id_from_log(plain))

    def test_prefers_init_over_result_and_supports_result_fallbacks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)

            # Prefers init over later result
            both = tmp / "both.log"
            both.write_text(
                "\n".join(
                    [
                        json.dumps({"event": "init", "conversation_id": "cid-init"}),
                        json.dumps(
                            {
                                "event": "result",
                                "result": {"conversation_id": "cid-result"},
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            self.assertEqual(extract_conversation_id_from_log(both), "cid-init")

            # Falls back to nested result.conversation_id
            nested = tmp / "nested.log"
            nested.write_text(
                json.dumps(
                    {"event": "result", "result": {"conversation_id": "cid-nested"}}
                )
                + "\n",
                encoding="utf-8",
            )
            self.assertEqual(extract_conversation_id_from_log(str(nested)), "cid-nested")

            # Falls back to top-level conversation_id on result when nested key absent
            top_level = tmp / "top.log"
            top_level.write_text(
                json.dumps(
                    {
                        "event": "result",
                        "conversation_id": "cid-top",
                        "result": {"status": "DONE"},
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            self.assertEqual(extract_conversation_id_from_log(top_level), "cid-top")

    def test_ignores_malformed_non_dict_blank_ids_and_invalid_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            noisy = Path(tmpdir) / "noisy.log"
            raw_bytes = (
                b"\xff\xfe invalid utf-8 bytes\n"
                b"{malformed json\n"
                b"[1, 2]\n"
                b'"str"\n'
                b'{"event": "init", "conversation_id": ""}\n'
                b'{"event": "init", "conversation_id": null}\n'
                b'{"event": "result", "result": {"conversation_id": "cid-recovered"}}\n'
            )
            noisy.write_bytes(raw_bytes)
            self.assertEqual(extract_conversation_id_from_log(noisy), "cid-recovered")

    def test_start_offset_scans_only_appended_turn_and_clamps_on_truncation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = Path(tmpdir) / "multi-turn.log"
            turn1 = json.dumps({"event": "init", "conversation_id": "cid-turn-1"}) + "\n"
            log_path.write_text(turn1, encoding="utf-8")
            offset_after_t1 = log_path.stat().st_size

            # Nothing appended since turn 1 -> returns None instead of stale cid-turn-1
            self.assertIsNone(
                extract_conversation_id_from_log(log_path, start_offset=offset_after_t1)
            )

            # Turn 2 appends a fresh init event -> returns cid-turn-2
            turn2 = json.dumps({"event": "init", "conversation_id": "cid-turn-2"}) + "\n"
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(turn2)
            self.assertEqual(
                extract_conversation_id_from_log(log_path, start_offset=offset_after_t1),
                "cid-turn-2",
            )

            # Offset past EOF (e.g. after log truncation/rotation) clamps to 0
            self.assertEqual(
                extract_conversation_id_from_log(log_path, start_offset=999_999),
                "cid-turn-1",
            )


class TestBrainDirSnapshotting(unittest.TestCase):
    """Verify resolve_brain_dir precedence, snapshot_brain_dirs, and capture_conversation_id."""

    def test_resolve_brain_dir_precedence_and_tilde_expansion(self) -> None:
        # 1. Explicit brain_dir overrides env and default_brain_dir
        resolved = resolve_brain_dir(
            brain_dir="~/explicit-brain",
            env={BRAIN_DIR_ENV_VAR: "/tmp/env-brain"},
            default_brain_dir="/tmp/default-brain",
        )
        self.assertEqual(resolved, Path("~/explicit-brain").expanduser())

        # 2. CONDUCTOR_BRAIN_DIR via env dict overrides default_brain_dir and expands ~
        resolved_env = resolve_brain_dir(
            brain_dir=None,
            env={BRAIN_DIR_ENV_VAR: "~/env-brain"},
            default_brain_dir="/tmp/default-brain",
        )
        self.assertEqual(resolved_env, Path("~/env-brain").expanduser())

        # 3. CONDUCTOR_BRAIN_DIR via os.environ overrides default_brain_dir
        with patch.dict(os.environ, {BRAIN_DIR_ENV_VAR: "/tmp/os-env-brain"}, clear=False):
            self.assertEqual(
                resolve_brain_dir(default_brain_dir="/tmp/default-brain"),
                Path("/tmp/os-env-brain"),
            )

        # 4. Empty or whitespace-only CONDUCTOR_BRAIN_DIR falls through
        for blank in ("", "   "):
            with self.subTest(blank=blank):
                self.assertEqual(
                    resolve_brain_dir(
                        env={BRAIN_DIR_ENV_VAR: blank},
                        default_brain_dir="~/fallback-brain",
                    ),
                    Path("~/fallback-brain").expanduser(),
                )
                self.assertEqual(
                    resolve_brain_dir(env={BRAIN_DIR_ENV_VAR: blank}),
                    DEFAULT_BRAIN_DIR,
                )

        # 5. Unset overrides return DEFAULT_BRAIN_DIR
        self.assertEqual(resolve_brain_dir(env={}), DEFAULT_BRAIN_DIR)

    def test_snapshot_brain_dirs_filters_files_and_honors_env_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            brain = Path(tmpdir) / "brain"
            brain.mkdir()
            (brain / "conv-a").mkdir()
            (brain / "conv-b").mkdir()
            (brain / ".DS_Store").write_text("junk", encoding="utf-8")

            self.assertEqual(snapshot_brain_dirs(brain_dir=brain), {"conv-a", "conv-b"})

            # Missing path or regular file returns empty set
            self.assertEqual(snapshot_brain_dirs(brain_dir=Path(tmpdir) / "missing"), set())
            self.assertEqual(snapshot_brain_dirs(brain_dir=brain / ".DS_Store"), set())

            # Honors CONDUCTOR_BRAIN_DIR via env and os.environ when brain_dir=None
            self.assertEqual(
                snapshot_brain_dirs(env={BRAIN_DIR_ENV_VAR: str(brain)}),
                {"conv-a", "conv-b"},
            )
            with patch.dict(os.environ, {BRAIN_DIR_ENV_VAR: str(brain)}, clear=False):
                self.assertEqual(snapshot_brain_dirs(), {"conv-a", "conv-b"})

    def test_capture_conversation_id_new_dir_diff_and_min_mtime(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            brain = Path(tmpdir) / "brain"
            brain.mkdir()
            old_dir = brain / "conv-existing"
            old_dir.mkdir()
            before = snapshot_brain_dirs(brain)

            new_a = brain / "conv-new-older"
            new_b = brain / "conv-new-newer"
            new_a.mkdir()
            new_b.mkdir()
            os.utime(new_a, (1000.0, 1000.0))
            os.utime(new_b, (2000.0, 2000.0))

            # Selects newest new directory
            self.assertEqual(
                capture_conversation_id(before, brain_dir=brain),
                "conv-new-newer",
            )

            # Respects min_mtime when matching dirs exist
            self.assertEqual(
                capture_conversation_id(before, brain_dir=brain, min_mtime=1500.0),
                "conv-new-newer",
            )

            # Falls back to newest new dir when none meet min_mtime
            self.assertEqual(
                capture_conversation_id(before, brain_dir=brain, min_mtime=5000.0),
                "conv-new-newer",
            )

            # Honors CONDUCTOR_BRAIN_DIR when brain_dir=None
            self.assertEqual(
                capture_conversation_id(before, env={BRAIN_DIR_ENV_VAR: str(brain)}),
                "conv-new-newer",
            )

            # Missing brain dir returns None
            self.assertIsNone(
                capture_conversation_id(set(), brain_dir=Path(tmpdir) / "does-not-exist")
            )

    def test_capture_conversation_id_transcript_fallback_and_min_mtime(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            brain = Path(tmpdir) / "brain"
            brain.mkdir()

            conv_nested = brain / "conv-nested"
            nested_log = conv_nested / ".system_generated" / "logs" / "transcript.jsonl"
            nested_log.parent.mkdir(parents=True)
            nested_log.write_text("{}\n", encoding="utf-8")
            os.utime(nested_log, (3000.0, 3000.0))

            conv_flat = brain / "conv-flat"
            conv_flat.mkdir()
            flat_log = conv_flat / "transcript.jsonl"
            flat_log.write_text("{}\n", encoding="utf-8")
            os.utime(flat_log, (2500.0, 2500.0))

            before = snapshot_brain_dirs(brain)

            # No new dirs: picks newest transcript (.system_generated/logs/transcript.jsonl)
            self.assertEqual(
                capture_conversation_id(before, brain_dir=brain, min_mtime=2000.0),
                "conv-nested",
            )

            # Flat transcript wins when newer
            os.utime(flat_log, (4000.0, 4000.0))
            self.assertEqual(
                capture_conversation_id(before, brain_dir=brain, min_mtime=2000.0),
                "conv-flat",
            )

            # Returns None when all transcripts are older than min_mtime
            self.assertIsNone(
                capture_conversation_id(before, brain_dir=brain, min_mtime=5000.0)
            )


if __name__ == "__main__":
    unittest.main()
