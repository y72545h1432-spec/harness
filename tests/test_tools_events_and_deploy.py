from __future__ import annotations

from pathlib import Path

from harness.tools.deploy import AdapterTarget, check_sync, deploy_targets
from harness.tools.events import (
    EventType,
    RuntimeKind,
    from_antigravity_payload,
    from_claude_payload,
)


def test_from_claude_payload_normalizes_fields() -> None:
    ev = from_claude_payload(
        EventType.PRE_TOOL,
        {
            "cwd": "C:\\Users\\you\\harness",
            "tool_name": "Bash",
            "tool_input": {"command": "py -X utf8 -m pytest"},
            "session_id": "sess-1",
        },
    )
    assert ev.runtime is RuntimeKind.CLAUDE_CODE
    assert ev.event_type is EventType.PRE_TOOL
    assert ev.tool_name == "Bash"
    assert ev.tool_input["command"] == "py -X utf8 -m pytest"
    assert ev.session_id == "sess-1"


def test_from_antigravity_payload_maps_tools_uniformly() -> None:
    ev_cmd = from_antigravity_payload(
        EventType.PRE_TOOL,
        {
            "workspacePaths": ["C:\\Users\\you\\harness"],
            "conversationId": "conv-1",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}},
        },
    )
    assert ev_cmd.runtime is RuntimeKind.ANTIGRAVITY
    assert ev_cmd.tool_name == "PowerShell"
    assert ev_cmd.tool_input == {"command": "git status"}
    assert ev_cmd.cwd == "C:\\Users\\you\\harness"
    assert ev_cmd.session_id == "conv-1"

    ev_write = from_antigravity_payload(
        EventType.PRE_TOOL,
        {"toolCall": {"name": "write_file", "args": {"Path": "a.py", "Content": "x = 1\n"}}},
    )
    assert ev_write.tool_name == "Write"
    assert ev_write.tool_input == {"file_path": "a.py", "content": "x = 1\n"}

    ev_edit = from_antigravity_payload(
        EventType.PRE_TOOL,
        {
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": "a.py", "Target": "x = 1", "Replacement": "x = 2"},
            }
        },
    )
    assert ev_edit.tool_name == "Edit"
    assert ev_edit.tool_input == {"file_path": "a.py", "old_string": "x = 1", "new_string": "x = 2"}


def test_check_sync_and_deploy_targets(tmp_path: Path) -> None:
    src = tmp_path / "canonical.md"
    dst_sync = tmp_path / "deployed_ok.md"
    dst_drift = tmp_path / "deployed_drift.md"
    dst_missing = tmp_path / "nested" / "missing.md"

    src.write_text("regla canonica\n", encoding="utf-8")
    dst_sync.write_text("regla canonica\n", encoding="utf-8")
    dst_drift.write_text("copia vieja\n", encoding="utf-8")

    targets = [
        AdapterTarget("ok", src, dst_sync),
        AdapterTarget("drift", src, dst_drift),
        AdapterTarget("missing", src, dst_missing),
    ]
    before = {s.name: s for s in check_sync(targets)}
    assert before["ok"].state == "in_sync"
    assert before["drift"].state == "drifted"
    assert before["missing"].state == "missing_target"

    after = deploy_targets(targets)
    assert all(s.state == "in_sync" for s in after)
    assert dst_missing.read_text(encoding="utf-8") == "regla canonica\n"
