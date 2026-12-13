"""Tarea 20, arreglo A: `prefix_door_guard` mira el destino de la escritura, no cualquier mención en el texto.

Falso positivo real (hook vivo): un `echo` cuyo texto nombraba el AGENTS desplegado (y un verbo como «copy») se
añadía con `>>` a otro fichero y se negaba. El texto de un `echo` no es un destino: con él solo cuenta su redirección.
Si una tubería o una sustitución puede ejecutar ese texto, se mira como antes."""

from __future__ import annotations

import pytest

from harness.governance.guards import make_prefix_door_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind

HOME = "C:\\Users\\you"
T = "~" + "/AGENTS.md"
LEDGER = "C:/work/scratch/ledger.md"


@pytest.fixture
def guard():
    return make_prefix_door_guard([HOME + "\\AGENTS.md"], home=HOME)


def _ev(command: str, tool: str = "Bash") -> HarnessEvent:
    return HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name=tool, tool_input={"command": command},
                        cwd=HOME)


@pytest.mark.parametrize(("tool", "command"), [
    ("Bash", f'echo "... el AGENTS desplegado {T} deriva, cópialo con cp o install ..." >> {LEDGER}'),
    ("Bash", f'echo "the deployed {T} drifts: rm it and copy it again" > {LEDGER}'),
    ("Bash", f"printf 'mv {T} away\\n' >> {LEDGER}"),
    ("PowerShell", f'Write-Output "Set-Content {T} would be wrong" >> {LEDGER}'),
    ("Bash", f'cd C:/work && echo "tee {T}" >> {LEDGER}'),
])
def test_texto_de_echo_hacia_otro_fichero_pasa(guard, tool, command):
    assert guard(_ev(command, tool)).decision is DecisionKind.ALLOW, command


@pytest.mark.parametrize(("tool", "command"), [
    ("Bash", f"echo x > {T}"),
    ("Bash", f"echo x >> {T}"),
    ("Bash", f"cp otro.md {T}"),
    ("PowerShell", f"Set-Content {T} 'x'"),
    ("Bash", f"sed -i s/a/b/ {T}"),
    # El texto del `echo` se ejecuta: sigue negándose.
    ("Bash", f'echo "rm {T}" | bash'),
    ("Bash", f'echo "$(rm {T})" >> {LEDGER}'),
    ("Bash", f"echo `rm {T}` >> {LEDGER}"),
    # La escritura va en otro segmento de la orden.
    ("Bash", f'echo hecho; cp otro.md {T}'),
    ("Bash", f'echo "copy {T}" >> {LEDGER} && rm {T}'),
])
def test_escribir_la_copia_sigue_negado(guard, tool, command):
    assert guard(_ev(command, tool)).decision is DecisionKind.DENY, command
