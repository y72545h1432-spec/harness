"""Regression tests for Windows 64-bit ctypes, MultiEdit guards, .ps1 shims, and POSIX settings_patch."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path

from harness.execution import resources
from harness.governance.package_guard import make_package_install_guard
from harness.governance.resilience_guards import placeholder_truncation_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind
from harness.tools.settings_patch import is_harness_command


def test_windows_job_dlls_configure_64bit_void_p_signatures() -> None:
    if os.name != "nt" or not hasattr(ctypes, "WinDLL"):
        return
    k32, ntdll = resources._win_job_dlls()
    assert k32.CreateJobObjectW.restype is ctypes.c_void_p
    assert k32.AssignProcessToJobObject.argtypes == [ctypes.c_void_p, ctypes.c_void_p]
    assert k32.TerminateJobObject.argtypes == [ctypes.c_void_p, ctypes.c_uint]
    assert k32.CloseHandle.argtypes == [ctypes.c_void_p]
    assert ntdll.NtResumeProcess.argtypes == [ctypes.c_void_p]


def test_package_install_guard_catches_ps1_and_bat_shims(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text('{"dependencies": {"lodash": "^4.0.0"}}\n', encoding="utf-8")
    guard = make_package_install_guard(undeclared="deny")
    for cmd in ("npm.ps1 install evil-pkg", "pnpm.ps1 add evil-pkg", "yarn.bat add evil-pkg"):
        ev = HarnessEvent(
            event_type=EventType.PRE_TOOL,
            runtime=RuntimeKind.CLAUDE_CODE,
            cwd=str(tmp_path),
            tool_name="PowerShell",
            tool_input={"command": cmd},
        )
        dec = guard(ev)
        assert dec.decision is DecisionKind.DENY, f"Expected DENY for {cmd!r}"


def test_placeholder_truncation_guard_inspects_multiedit(tmp_path: Path) -> None:
    ev = HarnessEvent(
        event_type=EventType.PRE_TOOL,
        runtime=RuntimeKind.CLAUDE_CODE,
        cwd=str(tmp_path),
        tool_name="MultiEdit",
        tool_input={
            "file_path": str(tmp_path / "app.py"),
            "edits": [
                {"old_string": "x = 1", "new_string": "x = 2"},
                {"old_string": "def f():\n    return 1", "new_string": "def f():\n    # ... rest of code"},
            ],
        },
    )
    dec = placeholder_truncation_guard(ev)
    assert dec.decision is DecisionKind.WARN


def test_settings_patch_recognizes_unquoted_posix_python_paths() -> None:
    assert is_harness_command("/usr/bin/python3 -X utf8 -P -m harness._hook_entry claude-code PreToolUse")
    assert is_harness_command("/home/you/.venv/bin/python -X utf8 -P -m harness._hook_entry antigravity PreToolUse")
    assert is_harness_command("/usr/local/bin/python3.12 -m harness._aux_entry notification")
    assert not is_harness_command("echo /usr/bin/python3 -m harness._hook_entry claude-code PreToolUse")
