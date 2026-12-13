"""Con la config rota el hook niega escrituras y comandos (salvo `harness config show|check`) y deja pasar lecturas."""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from harness.__main__ import main


@pytest.fixture()
def broken_home(monkeypatch, tmp_path: Path) -> Path:
    h = tmp_path / "home"
    (h / ".harness").mkdir(parents=True)
    (h / ".harness" / "config.toml").write_text("[harness\n", encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.delenv("HARNESS_OVERLAY", raising=False)
    return h


def _pre_tool(monkeypatch, capsys, payload: dict) -> tuple[int, str, str]:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    rc = main(["hook", "claude-code", "PreToolUse"])
    out, err = capsys.readouterr()
    return rc, out.strip(), err.strip()


def _assert_deny(rc: int, out: str, err: str) -> None:
    assert rc == 2
    data = json.loads(out)["hookSpecificOutput"]
    assert data["permissionDecision"] == "deny"
    assert "invalid harness config" in data["permissionDecisionReason"]
    assert "invalid harness config" in err


@pytest.mark.parametrize("tool", ["Write", "Edit", "NotebookEdit"])
def test_escrituras_niegan(broken_home, monkeypatch, capsys, tool):
    _assert_deny(*_pre_tool(monkeypatch, capsys, {"tool_name": tool, "tool_input": {"file_path": "x"}}))


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize(
    "cmd",
    ["ls", "git status", "harness config show; rm -rf x", "harness config check && ls", "harness config set"],
)
def test_comandos_cualesquiera_niegan(broken_home, monkeypatch, capsys, tool, cmd):
    _assert_deny(*_pre_tool(monkeypatch, capsys, {"tool_name": tool, "tool_input": {"command": cmd}}))


@pytest.mark.parametrize(
    "cmd",
    [
        "harness config check",
        "harness config show",
        "py -X utf8 -m harness config check",
        "py -X utf8 -m harness config show",
    ],
)
def test_config_check_y_show_pasan(broken_home, monkeypatch, capsys, cmd):
    rc, out, _ = _pre_tool(monkeypatch, capsys, {"tool_name": "Bash", "tool_input": {"command": cmd}})
    assert rc == 0 and out == ""


@pytest.mark.parametrize("tool", ["Read", "Grep", "Glob"])
def test_lecturas_pasan(broken_home, monkeypatch, capsys, tool):
    rc, out, _ = _pre_tool(monkeypatch, capsys, {"tool_name": tool, "tool_input": {"file_path": "x"}})
    assert rc == 0 and out == ""


@pytest.mark.parametrize("tool", ["mcp__fs__write_file", "Agent", "SomethingNew", ""])
def test_herramientas_desconocidas_niegan(broken_home, monkeypatch, capsys, tool):
    """Fail-closed: lo que no es una lectura conocida ni el diagnóstico se niega."""
    _assert_deny(*_pre_tool(monkeypatch, capsys, {"tool_name": tool, "tool_input": {"path": "x"}}))


@pytest.mark.parametrize("path", ["C:/work/app/.env", "/home/you/.ssh/id_" + "rsa", "~/.claude.json"])
def test_leer_una_credencial_se_niega_igual(broken_home, monkeypatch, capsys, path):
    rc, out, err = _pre_tool(monkeypatch, capsys, {"tool_name": "Read", "tool_input": {"file_path": path}})
    assert rc == 2
    data = json.loads(out)["hookSpecificOutput"]
    assert data["permissionDecision"] == "deny" and "invalid harness config" not in data["permissionDecisionReason"]
