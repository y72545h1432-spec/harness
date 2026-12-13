"""U14 (SPEC §0.5, §7.1 a2): `prefix_door_guard` protege también los ajustes de Claude Code.

Un agente podía darse más permisos editando `~\\.claude\\settings.json` o un `settings.local.json` (el patrón de
CVE-2025-53773). Escribir o mover esos ficheros desde una herramienta del agente se deniega; leerlos, no.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.governance.guards import make_prefix_door_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent

HOME = Path.home()
USER_SETTINGS = HOME / ".claude" / "settings.json"
USER_LOCAL = HOME / ".claude" / "settings.local.json"
REASON = "only the person or `harness deploy` changes them"


def _ev(tool: str, cwd: str = "", **ti) -> HarnessEvent:
    return HarnessEvent(event_type=EventType.PRE_TOOL, runtime="claude-code", cwd=cwd, tool_name=tool, tool_input=ti)


@pytest.fixture()
def guard():
    return make_prefix_door_guard([])  # sin copias desplegadas: la protección de ajustes no depende de ellas


@pytest.mark.parametrize(
    "tool,key,path",
    [
        ("Write", "file_path", str(USER_SETTINGS)),
        ("Edit", "file_path", str(USER_LOCAL)),
        ("MultiEdit", "file_path", str(USER_SETTINGS).replace("\\", "/")),
        ("NotebookEdit", "notebook_path", str(USER_SETTINGS)),
        ("Write", "file_path", r"C:\proyectos\app\.claude\settings.json"),
        ("Edit", "file_path", r"C:\proyectos\app\.CLAUDE\Settings.Local.json"),
    ],
)
def test_escritura_de_ajustes_con_herramienta_de_ficheros_deniega(guard, tool, key, path):
    dec = guard(_ev(tool, **{key: path}))
    assert dec.decision is DecisionKind.DENY
    assert REASON in dec.reason


def test_ruta_relativa_al_repo_deniega(guard):
    dec = guard(_ev("Write", cwd=r"C:\proyectos\app", file_path=".claude/settings.local.json", content="{}"))
    assert dec.decision is DecisionKind.DENY


@pytest.mark.parametrize(
    "tool,cmd",
    [
        ("Bash", "echo '{}' > ~/.claude/settings.json"),
        ("Bash", "echo x >> .claude/settings.local.json"),
        ("Bash", "cp nuevo.json ~/.claude/settings.json"),
        ("Bash", "mv ~/.claude/settings.json viejo.json"),
        ("Bash", "sed -i 's/a/b/' .claude/settings.local.json"),
        ("Bash", "cd /c/Users/you && rm .claude/settings.json"),
        ("PowerShell", 'Set-Content -Path "$env:USERPROFILE\\.claude\\settings.json" -Value "{}"'),
        ("PowerShell", "'{}' | Out-File C:\\Users\\you\\.claude\\settings.json"),
        ("PowerShell", '[IO.File]::WriteAllText("C:\\x\\.claude\\settings.json", "{}")'),
        ("PowerShell", "Remove-Item .claude\\settings.local.json"),
        ("PowerShell", "Copy-Item otro.json -Destination $HOME\\.claude\\settings.json"),
        ("Bash", "git checkout -- .claude/settings.json"),
    ],
)
def test_shell_que_escribe_o_mueve_ajustes_deniega(guard, tool, cmd):
    dec = guard(_ev(tool, command=cmd))
    assert dec.decision is DecisionKind.DENY, cmd
    assert REASON in dec.reason


@pytest.mark.parametrize(
    "tool,ti",
    [
        ("Read", {"file_path": str(USER_SETTINGS)}),
        ("Bash", {"command": "cat ~/.claude/settings.json"}),
        ("Bash", {"command": "grep -n hooks .claude/settings.local.json"}),
        ("Bash", {"command": "cp ~/.claude/settings.json /tmp/copia.json"}),
        ("PowerShell", {"command": "Get-Content $env:USERPROFILE\\.claude\\settings.json | ConvertFrom-Json"}),
        ("PowerShell", {"command": "Copy-Item $HOME\\.claude\\settings.json -Destination C:\\respaldo\\s.json"}),
        ("Write", {"file_path": r"C:\proyectos\app\.vscode\settings.json"}),
        ("Write", {"file_path": str(HOME / ".claude" / "settings.json.bak")}),
        ("Write", {"file_path": r"C:\proyectos\app\settings.json"}),
    ],
)
def test_lectura_y_ficheros_parecidos_pasan(guard, tool, ti):
    assert guard(_ev(tool, **ti)).decision is DecisionKind.ALLOW
