"""P1 y P2 del debate de diseño: el hook falla cerrado en PreTool y el motivo del deny sale por stderr.

- P1: entrada rota o error interno en un evento bloqueable (PreToolUse) => deny, nunca rc=1.
  En eventos no bloqueables (Stop, PostToolUse...) un deny no tiene sentido y en Stop crearía un bucle:
  ahí se deja pasar con un aviso por stderr.
- P2: con rc=2, Claude Code solo lee stderr; el motivo tiene que ir ahí.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from harness.__main__ import main
from harness.governance.guards import make_permissions_guard
from harness.tools.events import EventType, HarnessEvent

REPO = Path(__file__).resolve().parents[1]
ENV_FILE = "." + "env"


def _run(monkeypatch, capsys, runtime: str, event: str, raw: str) -> tuple[int, str, str]:
    monkeypatch.setattr("sys.stdin", io.StringIO(raw))
    rc = main(["hook", runtime, event])
    out, err = capsys.readouterr()
    return rc, out.strip(), err.strip()


@pytest.mark.parametrize("raw", ["{no es json", "[1, 2, 3]", '"texto"', "42"])
def test_claude_pretool_con_entrada_rota_deniega_con_rc2_y_motivo_en_stderr(monkeypatch, capsys, raw):
    rc, out, err = _run(monkeypatch, capsys, "claude-code", "PreToolUse", raw)
    assert rc == 2
    assert "hook" in err.lower() and err
    data = json.loads(out)
    assert data["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_antigravity_pretool_con_entrada_rota_emite_deny_estructurado(monkeypatch, capsys):
    rc, out, err = _run(monkeypatch, capsys, "antigravity", "PreToolUse", "{no es json")
    data = json.loads(out)
    assert data["decision"] == "deny" and data["reason"]
    assert rc == 0  # el driver de Antigravity declara exit_codes.deny = 0
    assert err


@pytest.mark.parametrize("event", ["Stop", "PostToolUse", "SessionStart"])
def test_evento_no_bloqueable_con_entrada_rota_deja_pasar_con_aviso(monkeypatch, capsys, event):
    rc, out, err = _run(monkeypatch, capsys, "claude-code", event, "{no es json")
    assert rc == 0
    assert "hook" in err.lower()


@pytest.mark.parametrize("event", ["EventoDesconocido", "PreToolUses"])
def test_evento_desconocido_falla_cerrado(monkeypatch, capsys, event):
    # Revisión de Antigravity, ronda 2: un typo en settings.json no puede dejar pasar la herramienta.
    rc, out, err = _run(monkeypatch, capsys, "claude-code", event, "{}")
    assert rc == 2 and "blocked" in err
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_evento_nativo_que_el_driver_mapea_a_pretool_falla_cerrado(monkeypatch, capsys, tmp_path):
    import harness.hook_cli as cli

    spec = json.loads((REPO / "adapters" / "drivers" / "claude-code.json").read_text(encoding="utf-8"))
    spec.update(driver_id="driver-de-prueba", aliases=[], event_map={"BeforeTool": "PreTool", "AfterTool": "PostTool"})
    (tmp_path / "prueba.json").write_text(json.dumps(spec), encoding="utf-8")
    monkeypatch.setattr("sys.stdin", io.StringIO("{no es json"))
    assert cli._cmd_hook_safe("driver-de-prueba", "BeforeTool", drivers_dir=tmp_path) == 2
    monkeypatch.setattr("sys.stdin", io.StringIO("{no es json"))
    assert cli._cmd_hook_safe("driver-de-prueba", "AfterTool", drivers_dir=tmp_path) == 0
    capsys.readouterr()


def test_runtime_desconocido_deniega_con_motivo_en_stderr(monkeypatch, capsys):
    rc, out, err = _run(monkeypatch, capsys, "runtime-inexistente", "PreToolUse", "{}")
    assert rc == 2 and "runtime-inexistente" in err


def test_deny_normal_de_claude_lleva_el_motivo_en_stderr(monkeypatch, capsys):
    raw = json.dumps({"hook_event_name": "PreToolUse", "cwd": str(REPO), "tool_name": "Read",
                      "tool_input": {"file_path": str(REPO / ENV_FILE)}})
    rc, out, err = _run(monkeypatch, capsys, "claude-code", "PreToolUse", raw)
    assert rc == 2
    reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert reason and reason in err


def test_allow_normal_no_escribe_en_stderr(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))  # un registro roto de la máquina la ponía en rojo
    raw = json.dumps({"hook_event_name": "PreToolUse", "cwd": str(REPO), "tool_name": "Read",
                      "tool_input": {"file_path": str(REPO / "README.md")}})
    rc, out, err = _run(monkeypatch, capsys, "claude-code", "PreToolUse", raw)
    assert rc == 0 and err == ""


def test_error_interno_en_pretool_tambien_falla_cerrado(monkeypatch, capsys):
    import harness.hook_cli as cli

    def boom(*a, **k):
        raise RuntimeError("fallo simulado")

    monkeypatch.setattr(cli, "handle_runtime_event", boom)
    rc, out, err = _run(monkeypatch, capsys, "claude-code", "PreToolUse",
                        json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}))
    assert rc == 2 and "RuntimeError" in err


def test_permissions_guard_deniega_si_la_politica_existe_pero_no_se_lee(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    bad = tmp_path / "permissions.json"
    bad.write_text("{esto no es json", encoding="utf-8")
    guard = make_permissions_guard(repo, compiled_permissions_path=bad)
    outside = tmp_path / "fuera" / "x.md"
    ev = HarnessEvent(event_type=EventType.PRE_TOOL, runtime="claude-code", cwd=str(repo),
                      tool_name="Write", tool_input={"file_path": str(outside)})
    decision = guard(ev)
    assert decision.decision.name == "DENY"
    assert "cannot be read" in decision.reason
