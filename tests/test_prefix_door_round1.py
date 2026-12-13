"""Tarea 20, ronda 1 (5 y 10): `prefix_door_guard` tras el arreglo A.

- En PowerShell un `( … )` tras `echo`/`Write-Output` se ejecuta, y en bash `>( … )` es una sustitución de procesos:
  ese texto nunca es inerte. `( … )` dentro de comillas dobles sí lo es, salvo `$( … )`. Un `$(` o un acento grave
  en cualquier sitio de la orden sigue quitando la inercia a todo el texto, como antes.
- `>|` y `>&` son redirecciones: la `|` y el `&` no parten la orden ahí.
"""

from __future__ import annotations

import pytest

from harness.governance.guards import make_prefix_door_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind

HOME = "C:\\Users\\you"
T = "~" + "/AGENTS.md"
CFG = "~/.harness/config.toml"
LEDGER = "C:/work/scratch/ledger.md"


@pytest.fixture
def guard():
    return make_prefix_door_guard([HOME + "\\AGENTS.md", HOME + "\\.harness\\config.toml"], home=HOME)


def _ev(command: str, tool: str = "Bash") -> HarnessEvent:
    return HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name=tool, tool_input={"command": command},
                        cwd=HOME)


@pytest.mark.parametrize(("tool", "command"), [
    ("PowerShell", f"echo (Set-Content {T} 'x')"),
    ("PowerShell", f"Write-Output (Copy-Item other.md {T})"),
    ("Bash", f"echo x > >(tee {T})"),
    ("Bash", f'echo "$(cp other.md {T})" >> {LEDGER}'),
    ("PowerShell", f"echo (Set-Content {CFG} 'profile = 1')"),
])
def test_texto_que_se_ejecuta_tras_echo_niega(guard, tool, command):
    assert guard(_ev(command, tool)).decision is DecisionKind.DENY, command


@pytest.mark.parametrize(("tool", "command"), [
    ("Bash", f"echo x >| {T}"),
    ("Bash", f"echo x >& {T}"),
    ("Bash", f"echo x >| {CFG}"),
    ("Bash", f"echo x >& {CFG}"),
])
def test_redirecciones_con_barra_o_ampersand_niegan(guard, tool, command):
    assert guard(_ev(command, tool)).decision is DecisionKind.DENY, command


@pytest.mark.parametrize(("tool", "command"), [
    ("PowerShell", f"echo (Get-Date) >> {LEDGER}"),
    ("Bash", f'echo "the deployed {T} (copy it again later)" >> {LEDGER}'),
    ("Bash", f"echo x >| {LEDGER}"),
    ("Bash", f"make build 2>&1 | tee {LEDGER}"),
])
def test_lo_que_no_escribe_lo_protegido_pasa(guard, tool, command):
    assert guard(_ev(command, tool)).decision is DecisionKind.ALLOW, command
