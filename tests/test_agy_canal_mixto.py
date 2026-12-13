"""Canal mixto de Antigravity (ronda 12, aprobado por Antigravity con la opción (a)): `agy_bridge.py` sigue entero en
los 5 eventos y v2 entra solo en `PreToolUse` para las herramientas que hoy nadie vigila. Los matchers no se solapan,
así que ninguna herramienta pasa por dos hooks. El fichero se borra al cerrar P11 (todo v2)."""
from __future__ import annotations

import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TRANSICION = REPO / "adapters" / "antigravity-hooks-transicion.json"
V2_TOOLS = {"read_file", "search_web", "run_workflow", "call_mcp_tool", "read_resource", "manage_task", "schedule",
            "send_message", "invoke_subagent"}
V1_TOOLS = {"run_command", "write_file", "edit_file"}
UI_TOOLS = {"update_focus", "update_steps", "enter_plan_mode", "exit_plan_mode", "finish", "ask_question"}


def _cfg() -> dict:
    return json.loads(TRANSICION.read_text(encoding="utf-8"))["{namespace}"]  # plantilla (C9): la clave es el namespace


def _groups_by_target(cfg: dict) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for group in cfg["PreToolUse"]:
        command = group["hooks"][0]["command"]
        target = "v2" if "-m harness._hook_entry" in command else "v1" if "agy_bridge.py" in command else "?"
        out.setdefault(target, set()).update(group["matcher"].split("|"))
    return out


def test_esquema_de_hooks_md():
    cfg = _cfg()
    assert set(cfg) == {"SessionStart", "PreInvocation", "PreToolUse", "PostToolUse", "Stop"}
    for ev in ("SessionStart", "PreInvocation", "Stop"):
        assert isinstance(cfg[ev], list) and cfg[ev] and "matcher" not in cfg[ev][0]
        assert cfg[ev][0]["type"] == "command" and cfg[ev][0]["timeout"] > 0
    for ev in ("PreToolUse", "PostToolUse"):
        for group in cfg[ev]:
            assert group["matcher"] and group["matcher"] != "*"
            assert group["hooks"] and group["hooks"][0]["type"] == "command"


def test_agy_bridge_sigue_en_los_cinco_eventos():
    cfg = _cfg()
    for ev in ("SessionStart", "PreInvocation", "Stop"):
        assert f"agy_bridge.py {ev}" in cfg[ev][0]["command"]
    assert any(f"agy_bridge.py PostToolUse" in g["hooks"][0]["command"] for g in cfg["PostToolUse"])
    assert _groups_by_target(cfg)["v1"] == V1_TOOLS


def test_v2_solo_lo_que_nadie_vigila_y_sin_solapes():
    groups = _groups_by_target(_cfg())
    assert set(groups) == {"v1", "v2"}
    assert groups["v2"] == V2_TOOLS
    assert groups["v1"].isdisjoint(groups["v2"])
    assert UI_TOOLS.isdisjoint(groups["v1"] | groups["v2"])
    v2_cmd = [g for g in _cfg()["PreToolUse"] if "-m harness._hook_entry" in g["hooks"][0]["command"]][0]["hooks"][0]["command"]
    assert "antigravity PreToolUse" in v2_cmd
