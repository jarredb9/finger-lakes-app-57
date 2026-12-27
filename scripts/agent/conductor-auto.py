#!/usr/bin/env python3
"""Python-3.6-safe CLI shim delegating to `conductor_tools.auto_cli`."""

import os
import shutil
import sys

_MIN_PYTHON = (3, 11)
_REEXEC_CANDIDATES = ("python3.12", "python3.11")
_REEXEC_GUARD_ENV = "CONDUCTOR_TOOLS_REEXEC_ATTEMPTED"


def _reexec_if_needed() -> None:
    """Re-exec under python3.12 or python3.11 when running on Python < 3.11."""
    if sys.version_info >= _MIN_PYTHON:
        os.environ.pop(_REEXEC_GUARD_ENV, None)
        return

    if os.environ.get(_REEXEC_GUARD_ENV) == "1":
        sys.stderr.write(
            "Error: conductor-tools requires Python 3.11+ (python3.12 or python3.11), "
            "but re-exec remained on Python %d.%d.\n"
            % (sys.version_info[0], sys.version_info[1])
        )
        raise SystemExit(1)

    script_path = os.path.abspath(__file__)
    current_exe = os.path.realpath(sys.executable) if sys.executable else ""

    for candidate in _REEXEC_CANDIDATES:
        target = shutil.which(candidate)
        if target is None:
            continue
        if current_exe and os.path.realpath(target) == current_exe:
            continue
        os.environ[_REEXEC_GUARD_ENV] = "1"
        try:
            os.execvp(target, [target, script_path] + sys.argv[1:])
        except OSError:
            os.environ.pop(_REEXEC_GUARD_ENV, None)

    sys.stderr.write(
        "Error: conductor-tools requires Python 3.11+ (detected Python %d.%d). "
        "Please install python3.12 or python3.11 and ensure it is on PATH.\n"
        % (sys.version_info[0], sys.version_info[1])
    )
    raise SystemExit(1)


def _configure_line_buffering() -> None:
    """Best-effort enable line buffering on stdout/stderr for streamed logs."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(line_buffering=True)
            except Exception:
                pass


def _bootstrap_package_path() -> str:
    """Resolve and prepend `<repo>/scripts/conductor-tools` to `sys.path`."""
    script_dir = os.path.dirname(os.path.realpath(__file__))
    tools_dir = os.path.abspath(os.path.join(script_dir, "..", "conductor-tools"))
    if not os.path.isdir(tools_dir):
        sys.stderr.write(
            "Error: conductor_tools package directory not found at %s\n" % tools_dir
        )
        raise SystemExit(1)
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    return tools_dir


def main() -> int:
    """Ensure Python >= 3.11, bootstrap `conductor_tools`, and run the target CLI."""
    _reexec_if_needed()
    _configure_line_buffering()
    _bootstrap_package_path()
    from conductor_tools.auto_cli import main as cli_main

    return int(cli_main())


if __name__ == "__main__":
    raise SystemExit(main())
