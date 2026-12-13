"""P9, comparativa credenciales_hook (v1) contra credentials_guard (v2) sobre 12.980 comandos reales de Claude Code
(ronda 8): v1 no negó nada que v2 dejara pasar, y v2 negó unos 58 que v1 dejaba pasar, todos patrones de `grep`
entre comillas (`"[a-z_]*"`) leídos como comodines. Bash no expande comodines entre comillas; PowerShell sí los
expande en las rutas de sus cmdlets, así que allí se siguen mirando."""
from __future__ import annotations

import pytest

from harness.governance.guards import credentials_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent


def _d(tool: str, cmd: str) -> DecisionKind:
    return credentials_guard(HarnessEvent(event_type=EventType.PRE_TOOL, runtime="claude-code", tool_name=tool,
                                          tool_input={"command": cmd})).decision


@pytest.mark.parametrize("cmd", [
    'grep -n "api\\.[a-z_]*(" src/demo/ui/app.js | grep -o "api\\.[a-z_]*" | sort | uniq',
    "grep -o '\"estilo\": *\"[a-z]*\"' musica/pistas.json | sort | uniq -c",
    'grep -o "A()\\.[a-zA-Z_]*" src/demo/ui/app.js',
    'grep -hoE "^\\s*(from|import) [a-zA-Z_][a-zA-Z0-9_]*" guards/credenciales_hook.py',
])
def test_patron_de_grep_entre_comillas_no_es_comodin_en_bash(cmd):
    assert _d("Bash", cmd) is DecisionKind.ALLOW


@pytest.mark.parametrize("cmd", [
    "cat ~/cred*.json",
    "ls ~/.ssh/id_*",
    'echo "$(cat ~/cred*.json)"',
    "cat `ls ~/cred*.json`",
])
def test_comodin_fuera_de_comillas_sigue_negado_en_bash(cmd):
    assert _d("Bash", cmd) is DecisionKind.DENY


def test_powershell_expande_comodines_entre_comillas_y_se_sigue_negando():
    assert _d("PowerShell", 'Get-Content "C:\\Users\\you\\cred*.json"') is DecisionKind.DENY
