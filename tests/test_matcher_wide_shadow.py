"""U4 (SPEC §0.5, §7.1 a2): matcher amplio, primero en sombra.

El líder ampliará el matcher de PreToolUse y PostToolUse en `settings.json` a Agent, Task, Skill, Grep, Glob,
WebFetch, WebSearch y `mcp__.*`. Antes de eso: para una herramienta que NO estaba en el matcher de hoy, el arnés
evalúa las guardas pero fuerza ALLOW y anota en `state_root/shadow/matcher_wide.jsonl` lo que habría decidido.
Las herramientas de siempre siguen igual.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from harness.__main__ import main
from harness.governance.bridge import LEGACY_MATCHER, handle_runtime_event
from harness.governance.registry import GuardRegistry, GuardSpec
from harness.tools.events import DecisionKind, EventType, GuardDecision

REPO = Path(__file__).resolve().parents[1]
DRIVERS = REPO / "adapters" / "drivers"


def _deny_all_registry() -> GuardRegistry:
    reg = GuardRegistry()
    reg.register(GuardSpec(
        profiles=("general", "projects"),
        id="niega_todo", sim_id="SIM-TEST", events=(EventType.PRE_TOOL, EventType.POST_TOOL),
        fn=lambda ev: GuardDecision("niega_todo", DecisionKind.DENY, "negado por la prueba"),
    ))
    return reg


def _payload(tool: str, event: str = "PreToolUse") -> dict:
    return {"hook_event_name": event, "session_id": "s-sombra", "cwd": "", "tool_name": tool,
            "tool_input": {"pattern": "x"}}


def _lines(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_matcher_de_hoy_es_el_de_settings():
    assert LEGACY_MATCHER[EventType.PRE_TOOL] == frozenset(
        {"Read", "Bash", "PowerShell", "Write", "Edit", "MultiEdit", "NotebookEdit", "Monitor"})
    assert LEGACY_MATCHER[EventType.POST_TOOL] == frozenset({"Bash", "PowerShell", "Edit", "Write", "NotebookEdit"})


@pytest.mark.parametrize("tool", ["Grep", "Glob", "Agent", "Task", "Skill", "WebFetch", "WebSearch",
                                  "mcp__demo__editor_place"])
def test_herramienta_nueva_en_pretool_pasa_y_deja_sombra(tmp_path, tool):
    shadow = tmp_path / "shadow" / "matcher_wide.jsonl"
    code, body = handle_runtime_event("claude-code", EventType.PRE_TOOL, _payload(tool), _deny_all_registry(),
                                      drivers_dir=DRIVERS, matcher_shadow_path=shadow)
    assert code == 0
    assert "permissionDecision" not in json.dumps(body)
    rec = _lines(shadow)[-1]
    assert rec["tool"] == tool and rec["event"] == "PreToolUse" and rec["would_decide"] == "DENY"
    g = rec["guards"][0]
    assert g["guard"] == "niega_todo" and g["decision"] == "DENY" and isinstance(g["ms"], float)
    assert isinstance(rec["total_ms"], float)


def test_bash_sigue_igual_y_no_deja_sombra(tmp_path):
    shadow = tmp_path / "shadow" / "matcher_wide.jsonl"
    payload = _payload("Bash")
    payload["tool_input"] = {"command": "git status"}
    code, body = handle_runtime_event("claude-code", EventType.PRE_TOOL, payload, _deny_all_registry(),
                                      drivers_dir=DRIVERS, matcher_shadow_path=shadow)
    assert code == 2 and body["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert _lines(shadow) == []


def test_posttool_usa_su_propio_matcher(tmp_path):
    shadow = tmp_path / "shadow" / "matcher_wide.jsonl"
    # Read y MultiEdit están en el matcher de PreToolUse pero no en el de PostToolUse: allí van en sombra.
    for tool in ("Read", "MultiEdit", "Grep"):
        code, body = handle_runtime_event("claude-code", EventType.POST_TOOL, _payload(tool, "PostToolUse"),
                                          _deny_all_registry(), drivers_dir=DRIVERS, matcher_shadow_path=shadow)
        assert code == 0 and body == {}
    assert [r["tool"] for r in _lines(shadow)] == ["Read", "MultiEdit", "Grep"]
    code, _ = handle_runtime_event("claude-code", EventType.POST_TOOL, _payload("Bash", "PostToolUse"),
                                   _deny_all_registry(), drivers_dir=DRIVERS, matcher_shadow_path=shadow)
    assert code == 2


def test_sin_ruta_de_sombra_tambien_fuerza_allow():
    code, _ = handle_runtime_event("claude-code", EventType.PRE_TOOL, _payload("Grep"), _deny_all_registry(),
                                   drivers_dir=DRIVERS)
    assert code == 0


def test_antigravity_no_entra_en_sombra(tmp_path):
    shadow = tmp_path / "shadow" / "matcher_wide.jsonl"
    payload = {"toolCall": {"name": "herramienta_rara", "args": {}}, "conversationId": "c"}
    code, body = handle_runtime_event("antigravity", EventType.PRE_TOOL, payload, _deny_all_registry(),
                                      drivers_dir=DRIVERS, matcher_shadow_path=shadow)
    assert body.get("decision") == "deny"
    assert _lines(shadow) == []


def test_hook_real_escribe_la_sombra_en_state_root(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    payload = {"hook_event_name": "PreToolUse", "session_id": "s1", "cwd": str(REPO), "tool_name": "Grep",
               "tool_input": {"pattern": "x", "path": str(REPO)}}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    rc = main(["hook", "claude-code", "PreToolUse"])
    capsys.readouterr()
    assert rc == 0
    rec = _lines(tmp_path / "state" / "shadow" / "matcher_wide.jsonl")[-1]
    assert rec["tool"] == "Grep" and rec["guards"]
