"""B3: heredoc_guard absorbe el aviso de acento grave dentro de comillas dobles de `heredoc_hook.py` de v1.

Dentro de comillas dobles bash EJECUTA el acento grave como sustitución de comando: un `git commit -m "... `x` ..."`
sale con 0 y el mensaje llega mutilado (v1 lo midió 5 veces el 2026-08-27). La regla de v1 avisaba también dentro
del cuerpo de un heredoc citado, donde el texto es literal: 324 de sus 340 avisos sobre 20 000 comandos reales eran
eso (el 99 % de falsos positivos de SIM-002). La regla portada salta cuerpos de heredoc y comentarios.
"""
from __future__ import annotations

import pytest

from harness.governance.guards import heredoc_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind

BT = "`"


def _decide(command: str, tool: str = "Bash"):
    ev = HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name=tool, tool_input={"command": command})
    return heredoc_guard(ev)


@pytest.mark.parametrize(
    "command",
    [
        f'git commit -m "texto con {BT}backtick{BT} dentro"',
        f'echo "muestra de los {BT}para{BT} literales"',
        f'grep -n "uno\\|leer.py{BT}\\." docs/x.md',
        f"cat <<'EOF'\ncuerpo literal\nEOF\necho \"luego {BT}x{BT}\"",
        f'py -c "print(1)" && git commit -m "fix: {BT}nombre:{BT} arreglado"',
    ],
)
def test_acento_grave_dentro_de_comillas_dobles_avisa(command: str) -> None:
    d = _decide(command)
    assert d.decision is DecisionKind.WARN
    assert d.reason.startswith("[backtick]")
    assert "single quotes" in d.reason and "-F" in d.reason and "$(" in d.reason


def test_monitor_tambien_avisa() -> None:
    assert _decide(f'echo "a {BT}b{BT} c"', tool="Monitor").decision is DecisionKind.WARN


@pytest.mark.parametrize(
    "command",
    [
        f"git commit -m 'texto con {BT}backtick{BT} dentro'",
        'echo "hoy es $(date)"',
        f'grep "foo" {BT}ls{BT}',
        f'echo "a \\{BT}b\\{BT} c"',
        f"cat > f.py <<'EOF'\nx = \"{BT}a{BT}\"\nEOF",
        f"cat > f.md <<EOF\nlinea \"{BT}a{BT}\"\nEOF",
        f"cat > f.md <<-'EOF'\n\tx = \"{BT}a{BT}\"\n\tEOF",
        f'ls  # nota "con {BT}x{BT}"',
        f"py -c 'print(\"{BT}a{BT}\")'",
        "echo \"sin acento\" 'y otro'",
    ],
)
def test_sin_sustitucion_en_comillas_dobles_no_avisa(command: str) -> None:
    assert _decide(command).decision is DecisionKind.ALLOW


def test_powershell_no_avisa_porque_el_acento_es_su_escape() -> None:
    cmd = "Start-Process x.exe -ArgumentList '/S',\"/LOG=`\"$log`\"\" -Wait"
    assert _decide(cmd, tool="PowerShell").decision is DecisionKind.ALLOW


def test_heredoc_con_doble_barra_sigue_avisando() -> None:
    d = _decide("py - <<'PY'\ns = 'a\\\\nb'\nPY")
    assert d.decision is DecisionKind.WARN and d.reason.startswith("[heredoc]")

