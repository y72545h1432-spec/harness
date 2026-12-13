"""Claude Code descarta un `hookSpecificOutput` sin `hookEventName`: los avisos de v2 no llegaban al
agente. Visto en vivo el 2026-11-30: el mismo aviso de v1 llegaba por su hook
propio, que sí lo pone, y no llegaba por v2."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.governance.bridge import handle_runtime_event
from harness.governance.registry import GuardRegistry, GuardSpec
from harness.tools.events import DecisionKind, DriverSpec, EventType, GuardDecision

_DRIVER = DriverSpec.from_dict(
    json.loads((Path(__file__).resolve().parents[1] / "adapters" / "drivers" / "claude-code.json").read_text(encoding="utf-8"))
)
_CASES = [
    (EventType.PRE_TOOL, "PreToolUse"),
    (EventType.POST_TOOL, "PostToolUse"),
    (EventType.PRE_PROMPT, "UserPromptSubmit"),
    (EventType.SESSION_START, "SessionStart"),
]


def _reg(event_type: EventType, kind: DecisionKind) -> GuardRegistry:
    reg = GuardRegistry()
    reg.register(GuardSpec(profiles=("general", "projects"), id="fake", sim_id="SIM-T", events=(event_type,),
                           fn=lambda ev: GuardDecision("fake", kind, "motivo de prueba"), fail_closed=False))
    return reg


@pytest.mark.parametrize("driver", [_DRIVER, None], ids=["con-driver", "sin-driver"])
@pytest.mark.parametrize(("event_type", "name"), _CASES)
@pytest.mark.parametrize("with_name", [True, False], ids=["payload-con-nombre", "payload-sin-nombre"])
def test_el_aviso_lleva_hook_event_name(event_type, name, driver, with_name, tmp_path):
    payload = {"cwd": str(tmp_path), "tool_name": "Bash", "tool_input": {"command": "ls"}, "prompt": "hola"}
    if with_name:
        payload["hook_event_name"] = name
    code, body = handle_runtime_event("claude-code", event_type, payload, _reg(event_type, DecisionKind.WARN),
                                      driver=driver)
    hso = body["hookSpecificOutput"]
    assert code == 0 and hso["hookEventName"] == name and "motivo de prueba" in hso["additionalContext"]


@pytest.mark.parametrize("driver", [_DRIVER, None], ids=["con-driver", "sin-driver"])
def test_el_deny_tambien_lo_lleva(driver, tmp_path):
    payload = {"hook_event_name": "PreToolUse", "cwd": str(tmp_path), "tool_name": "Bash", "tool_input": {"command": "ls"}}
    code, body = handle_runtime_event("claude-code", EventType.PRE_TOOL, payload, _reg(EventType.PRE_TOOL, DecisionKind.DENY),
                                      driver=driver)
    assert code == 2 and body["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
