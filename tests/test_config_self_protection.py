"""Tarea 20 (C12): `~/.harness/config.toml` (overlay y perfil) entra en el conjunto autoprotegido del hook.

El agente no lo escribe ni con `Write`/`Edit` ni con una orden de shell; leerlo sigue permitido. La persona lo cambia
desde su terminal (`harness install`/`uninstall` o a mano), donde no corre el hook."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness import hook_cli
from harness.execution.paths import HarnessPaths
from harness.governance.guards import make_prefix_door_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind

REPO = Path(__file__).resolve().parents[1]
HOME = "C:\\Users\\you"
CONFIG = HOME + "\\.harness\\config.toml"


def test_deployed_paths_del_hook_incluye_la_config(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    paths = HarnessPaths(REPO, tmp_path / "state", tmp_path / "m", tmp_path / "d", overlay_root=None)
    assert home / ".harness" / "config.toml" in hook_cli._deployed_paths(paths)
    assert tmp_path / "otro" / ".harness" / "config.toml" in hook_cli._deployed_paths(paths, tmp_path / "otro")


@pytest.fixture
def guard():
    return make_prefix_door_guard([HOME + "\\AGENTS.md", CONFIG], home=HOME)


def _ev(tool: str, arg: str) -> HarnessEvent:
    ti = {"command": arg} if tool in ("Bash", "PowerShell") else {"file_path": arg, "content": "x"}
    return HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name=tool, tool_input=ti, cwd="C:\\work")


@pytest.mark.parametrize(("tool", "arg"), [
    ("Write", CONFIG),
    ("Edit", "~/.harness/config.toml"),
    ("Write", "c:/users/you/.harness/config.toml"),
    ("Bash", "echo 'profile = \"general\"' > ~/.harness/config.toml"),
    ("Bash", "sed -i s/projects/general/ ~/.harness/config.toml"),
    ("Bash", "cp otra.toml $HOME/.harness/config.toml"),
    ("Bash", "rm ~/.harness/config.toml"),
    ("PowerShell", "Set-Content $env:USERPROFILE\\.harness\\config.toml 'x'"),
    ("PowerShell", "Remove-Item ~\\.harness\\config.toml"),
])
def test_el_agente_no_escribe_la_config(guard, tool, arg):
    d = guard(_ev(tool, arg))
    assert d.decision is DecisionKind.DENY, (tool, arg)
    assert "config" in d.reason.lower() and "the person picks" in d.reason


@pytest.mark.parametrize(("tool", "arg"), [
    ("Bash", "cat ~/.harness/config.toml"),
    ("PowerShell", "Get-Content ~\\.harness\\config.toml"),
    ("Bash", "grep profile ~/.harness/config.toml"),
    ("Write", HOME + "\\proyecto\\config.toml"),
    ("Bash", "echo x > C:/work/config.toml"),
])
def test_leer_la_config_u_otro_config_toml_pasa(guard, tool, arg):
    assert guard(_ev(tool, arg)).decision is DecisionKind.ALLOW, (tool, arg)


def test_la_copia_desplegada_conserva_su_motivo(guard):
    d = guard(_ev("Write", HOME + "\\AGENTS.md"))
    assert d.decision is DecisionKind.DENY and "deployed copy" in d.reason.lower()
