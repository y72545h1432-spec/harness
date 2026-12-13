"""Antigravity payload normalization: JSON-string args, batch edit_file Edits, and USER_REQUEST unwrapping."""

from __future__ import annotations

import json
from pathlib import Path

from harness.governance.bridge import handle_runtime_event
from harness.governance.guards import build_default_registry
from harness.tools.events import EventType, from_antigravity_payload, normalize_event, resolve_driver

REPO = Path(__file__).resolve().parents[1]
DRIVERS_DIR = REPO / "adapters" / "drivers"
ENV_NAME = "." + "env"


def _reg_all():
    return build_default_registry(enable_ola2_guards=True, enable_resilience_guards=True)


def test_stringified_tool_args_and_json_quoted_values_are_unwrapped(tmp_path: Path) -> None:
    driver = resolve_driver("antigravity", DRIVERS_DIR)
    assert driver is not None

    # Antigravity may send toolCall.args as a JSON string.
    ev_str_args = normalize_event(
        driver,
        EventType.PRE_TOOL,
        {
            "cwd": str(tmp_path),
            "toolCall": {
                "name": "read_file",
                "args": json.dumps({"Path": str(tmp_path / ENV_NAME)}),
            },
        },
        trust_tier="trusted_local",
    )
    assert ev_str_args.tool_name == "Read"
    assert ev_str_args.tool_input == {"file_path": str(tmp_path / ENV_NAME)}

    # Individual string values can arrive JSON-double-quoted (e.g. '"cat .env"').
    ev_quoted = normalize_event(
        driver,
        EventType.PRE_TOOL,
        {
            "cwd": str(tmp_path),
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": json.dumps("cat " + ENV_NAME)},
            },
        },
        trust_tier="trusted_local",
    )
    assert ev_quoted.tool_name == "PowerShell"
    assert ev_quoted.tool_input == {"command": "cat " + ENV_NAME}

    # End-to-end: credentials guard must deny both forms.
    reg = _reg_all()
    _, body_str = handle_runtime_event(
        "antigravity",
        EventType.PRE_TOOL,
        {
            "cwd": str(tmp_path),
            "toolCall": {
                "name": "read_file",
                "args": json.dumps({"Path": str(tmp_path / ENV_NAME)}),
            },
        },
        reg,
        drivers_dir=DRIVERS_DIR,
        trust_tier="trusted_local",
    )
    assert body_str["decision"] == "deny"

    _, body_quoted = handle_runtime_event(
        "antigravity",
        EventType.PRE_TOOL,
        {
            "cwd": str(tmp_path),
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": json.dumps("cat " + ENV_NAME)},
            },
        },
        reg,
        drivers_dir=DRIVERS_DIR,
        trust_tier="trusted_local",
    )
    assert body_quoted["decision"] == "deny"


def test_edit_file_batch_edits_array_populates_old_and_new_string(tmp_path: Path) -> None:
    driver = resolve_driver("antigravity", DRIVERS_DIR)
    assert driver is not None

    fake_secret = "ghp_" + "A" * 36
    ev = normalize_event(
        driver,
        EventType.PRE_TOOL,
        {
            "cwd": str(tmp_path),
            "toolCall": {
                "name": "edit_file",
                "args": {
                    "Path": str(tmp_path / "app.py"),
                    "Edits": [
                        {"Target": "a = 1", "Replacement": "a = 2"},
                        {"Target": "token = ''", "Replacement": f"token = '{fake_secret}'"},
                    ],
                },
            },
        },
        trust_tier="trusted_local",
    )
    assert ev.tool_name == "Edit"
    assert ev.tool_input["file_path"] == str(tmp_path / "app.py")
    assert "a = 1" in ev.tool_input["old_string"]
    assert "token = ''" in ev.tool_input["old_string"]
    assert "a = 2" in ev.tool_input["new_string"]
    assert fake_secret in ev.tool_input["new_string"]

    # End-to-end: secrets guard must catch inline token inside Edits batch.
    reg = _reg_all()
    _, body = handle_runtime_event(
        "antigravity",
        EventType.PRE_TOOL,
        {
            "cwd": str(tmp_path),
            "toolCall": {
                "name": "edit_file",
                "args": {
                    "Path": str(tmp_path / "app.py"),
                    "Edits": [
                        {"Target": "token = ''", "Replacement": f"token = '{fake_secret}'"},
                    ],
                },
            },
        },
        reg,
        drivers_dir=DRIVERS_DIR,
        trust_tier="trusted_local",
    )
    assert body["decision"] == "deny"


def test_preinvocation_unwraps_user_request_xml_tag(tmp_path: Path) -> None:
    driver = resolve_driver("antigravity", DRIVERS_DIR)
    assert driver is not None

    wrapped = (
        "<USER_REQUEST>\nFix the failing test\n</USER_REQUEST>\n"
        "<ADDITIONAL_METADATA>\nCurrent time: 2026-12-13\n</ADDITIONAL_METADATA>"
    )
    ev = normalize_event(
        driver,
        EventType.PRE_PROMPT,
        {"cwd": str(tmp_path), "lastUserInput": wrapped, "conversationId": "conv-1"},
        trust_tier="trusted_local",
    )
    assert ev.prompt == "Fix the failing test"

    ev_fallback = from_antigravity_payload(
        EventType.PRE_PROMPT,
        {"cwd": str(tmp_path), "lastUserInput": wrapped, "conversationId": "conv-1"},
        trust_tier="trusted_local",
    )
    assert ev_fallback.prompt == "Fix the failing test"
