"""C1: un PreToolUse sin nombre de herramienta falla cerrado (antes salía ALLOW sin pasar por guarda alguna)."""
from __future__ import annotations

import io
import json

import pytest

from harness.__main__ import main
from harness.governance.registry import GuardRegistry


def _run(monkeypatch, capsys, runtime: str, event: str, raw: str) -> tuple[int, str, str]:
    monkeypatch.setattr("sys.stdin", io.StringIO(raw))
    rc = main(["hook", runtime, event])
    out, err = capsys.readouterr()
    return rc, out.strip(), err.strip()


@pytest.fixture(autouse=True)
def _isolated_state(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("HARNESS_MEMORY_ROOT", str(tmp_path / "memory"))
    monkeypatch.setenv("HARNESS_DATA_ROOT", str(tmp_path / "data"))


@pytest.mark.parametrize("raw", ["", "   \n", "{}", '{"session_id": "s1"}', '{"tool_name": ""}'])
def test_claude_pretool_sin_tool_name_deniega(monkeypatch, capsys, raw):
    rc, out, err = _run(monkeypatch, capsys, "claude-code", "PreToolUse", raw)
    assert rc == 2
    data = json.loads(out)
    assert data["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "tool_name" in data["hookSpecificOutput"]["permissionDecisionReason"]
    assert "tool_name" in err


@pytest.mark.parametrize("raw", ["", "{}", '{"toolCall": {}}', '{"toolCall": {"args": {"Path": "x"}}}'])
def test_antigravity_pretool_sin_nombre_deniega(monkeypatch, capsys, raw):
    rc, out, err = _run(monkeypatch, capsys, "antigravity", "PreToolUse", raw)
    data = json.loads(out)
    assert data["decision"] == "deny"
    assert "toolCall.name" in data["reason"]


def test_claude_pretool_con_tool_name_sigue_pasando(monkeypatch, capsys):
    raw = json.dumps({"tool_name": "Read", "tool_input": {"file_path": "README.md"}, "cwd": "."})
    rc, out, _ = _run(monkeypatch, capsys, "claude-code", "PreToolUse", raw)
    assert rc == 0


@pytest.mark.parametrize("event", ["Stop", "SessionStart", "PostToolUse"])
def test_otros_eventos_con_stdin_vacio_siguen_como_hoy(monkeypatch, capsys, event):
    rc, out, _ = _run(monkeypatch, capsys, "claude-code", event, "")
    assert rc == 0


def test_registro_no_se_evalua_si_no_hay_nombre():
    # El deny sale antes de las guardas: un registro vacío no cambia el resultado.
    from harness.governance.bridge import handle_runtime_event
    from harness.tools.events import EventType, RuntimeKind

    code, body = handle_runtime_event(RuntimeKind.CLAUDE_CODE, EventType.PRE_TOOL, {}, GuardRegistry(), driver=None)
    assert code == 2
    assert body["hookSpecificOutput"]["permissionDecision"] == "deny"
