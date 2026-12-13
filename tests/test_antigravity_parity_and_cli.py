"""Regression tests for Antigravity parity (toolResponse, workspacePaths, Stop loop-breaker) and CLI entry point."""

from __future__ import annotations

import tomllib
from pathlib import Path

from harness.governance.bridge import handle_runtime_event
from harness.governance.guards import evidence_guard
from harness.governance.registry import GuardRegistry, GuardSpec
from harness.hook_cli import _resolve_active_repo_root
from harness.tools.events import DecisionKind, EventType, GuardDecision, HarnessEvent, RuntimeKind, extract_tool_output

REPO = Path(__file__).resolve().parents[1]
DRIVERS_DIR = REPO / "adapters" / "drivers"


def test_extract_tool_output_reads_antigravity_tool_response_without_driver() -> None:
    payload = {"toolResponse": "12 passed in 0.42s"}
    assert extract_tool_output(None, payload) == "12 passed in 0.42s"

    ev = HarnessEvent(
        event_type=EventType.POST_TOOL,
        runtime=RuntimeKind.ANTIGRAVITY,
        tool_name="PowerShell",
        tool_input={"command": "pytest -q"},
        raw=payload,
    )
    dec = evidence_guard(ev)
    assert dec.decision is DecisionKind.ALLOW


def test_resolve_active_repo_root_falls_back_to_workspace_paths(tmp_path: Path) -> None:
    ws = tmp_path / "project"
    ws.mkdir()
    resolved = _resolve_active_repo_root({"workspacePaths": [str(ws)]})
    assert resolved == ws.resolve()


def test_stop_hook_breaks_loop_on_continuation_active(tmp_path: Path) -> None:
    reg = GuardRegistry()
    reg.register(
        GuardSpec(
            profiles=("general", "projects"),
            id="stop_warn",
            sim_id="SIM-TEST",
            events=(EventType.STOP,),
            fn=lambda _ev: GuardDecision("stop_warn", DecisionKind.WARN, "remember to verify"),
            fail_closed=False,
        )
    )
    code1, body1 = handle_runtime_event(
        "antigravity",
        EventType.STOP,
        {"cwd": str(tmp_path), "continuationActive": False},
        reg,
        drivers_dir=DRIVERS_DIR,
    )
    assert code1 == 0
    assert body1 == {"decision": "continue", "reason": "remember to verify"}

    code2, body2 = handle_runtime_event(
        "antigravity",
        EventType.STOP,
        {"cwd": str(tmp_path), "continuationActive": True},
        reg,
        drivers_dir=DRIVERS_DIR,
    )
    assert code2 == 0
    assert body2 == {}


def test_pyproject_exposes_harness_console_script() -> None:
    data = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = (data.get("project") or {}).get("scripts") or {}
    assert scripts.get("harness") == "harness.__main__:main"
