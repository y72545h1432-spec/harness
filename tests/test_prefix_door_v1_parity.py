"""B3: prefix_door_guard cubre lo que niega `prefix_door_hook.py` de v1, para que v1 deje de correr (PORTED).

Comparativa de casos sintéticos (B3, 2 dic): v1 negaba 29 escrituras que v2 dejaba pasar: rutas con `~`, `$HOME`,
`$env:USERPROFILE` o `/c/`, barras dobles, nombre relativo al cwd, la ruta asignada a una variable que otro segmento
escribe y verbos que v2 no tenía (xcopy, robocopy, install, ln, dd, perl -i, icacls, attrib, [IO.File]::Write*,
shutil., os.replace). Leer la copia sigue sin negarse.
"""
from __future__ import annotations

import pytest

from harness.governance.guards import make_prefix_door_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind

HOME = "C:\\Users\\you"
TARGETS = [
    HOME + "\\AGENTS.md",
    HOME + "\\.claude\\rules\\claude-code.md",
    HOME + "\\.gemini\\config\\plugins\\eco\\rules\\AGENTS.md",
]


@pytest.fixture
def guard():
    return make_prefix_door_guard(TARGETS, home=HOME)


def _ev(tool: str, arg: str, cwd: str = HOME) -> HarnessEvent:
    ti = {"command": arg} if tool in ("Bash", "PowerShell", "Monitor") else {"file_path": arg, "content": "x"}
    return HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name=tool, tool_input=ti, cwd=cwd)


@pytest.mark.parametrize(
    ("tool", "arg", "cwd"),
    [
        ("Bash", "echo x > ~/AGENTS.md", HOME),
        ("Bash", "echo x >> $HOME/AGENTS.md", HOME),
        ("Bash", "echo x >> ${HOME}/AGENTS.md", HOME),
        ("Bash", "rm /c/Users/you/AGENTS.md", HOME),
        ("Bash", "cp foo /c/Users/you/.claude/rules/claude-code.md", HOME),
        ("Bash", "echo x > /c/Users/you/AGENTS.md", HOME),
        ("PowerShell", "Set-Content $env:USERPROFILE\\AGENTS.md x", HOME),
        ("PowerShell", 'Set-Content "$HOME\\AGENTS.md" x', HOME),
        ("PowerShell", "Set-Content ~\\AGENTS.md x", HOME),
        ("Bash", "rm C:\\\\Users\\\\you\\\\AGENTS.md", HOME),
        ("Bash", "rm AGENTS.md", HOME),
        ("Bash", "rm ./AGENTS.md", HOME),
        ("Bash", "rm .claude/rules/claude-code.md", HOME),
        ("Bash", "T=C:/Users/you/AGENTS.md; rm $T", HOME),
        ("Bash", 'T=~/AGENTS.md\nrm "$T"', HOME),
        ("Bash", "xcopy foo C:\\Users\\you\\AGENTS.md", HOME),
        ("Bash", "robocopy a C:\\Users\\you\\AGENTS.md", HOME),
        ("Bash", "install -m 644 x C:/Users/you/AGENTS.md", HOME),
        ("Bash", "ln -sf x C:/Users/you/AGENTS.md", HOME),
        ("Bash", "dd if=x of=C:/Users/you/AGENTS.md", HOME),
        ("Bash", "perl -pi -e s/a/b/ C:/Users/you/AGENTS.md", HOME),
        ("PowerShell", "[IO.File]::WriteAllText('C:\\Users\\you\\AGENTS.md','x')", HOME),
        ("Bash", "py -c \"import shutil; shutil.copy('x', r'C:\\Users\\you\\AGENTS.md')\"", HOME),
        ("Bash", "py -c \"import os; os.replace('x', r'C:\\Users\\you\\AGENTS.md')\"", HOME),
        ("Bash", "icacls C:\\Users\\you\\AGENTS.md /grant x:F", HOME),
        ("Bash", "attrib -r C:\\Users\\you\\AGENTS.md", HOME),
        ("Bash", "sed -i s/a/b/ C:/Users/you/AGENTS.md.", HOME),
        ("Monitor", "echo x > ~/AGENTS.md", HOME),
        ("Write", "/c/Users/you/AGENTS.md", HOME),
        ("Write", "~/AGENTS.md", HOME),
        # Lo que v2 ya negaba sigue negándose.
        ("Bash", 'echo x > "C:\\\\Users\\\\you\\\\AGENTS.md"', HOME),
        ("Bash", "py -c \"open(r'C:\\Users\\you\\AGENTS.md','w').write('x')\"", HOME),
        ("Write", "C:\\Users\\you\\AGENTS.md", HOME),
        ("Write", "c:/users/you/agents.md", HOME),
        ("Write", "C:\\Users\\you\\AGENTS.md.", HOME),
        ("Write", "\\\\?\\C:\\Users\\you\\AGENTS.md", HOME),
        ("Write", "C:\\Users\\you\\AGENTS.md::$DATA", HOME),
        ("Write", "AGENTS.md", HOME),
        ("Write", "..\\AGENTS.md", HOME + "\\harness"),
        ("Edit", HOME + "\\.gemini\\config\\plugins\\eco\\rules\\AGENTS.md", HOME),
    ],
)
def test_escritura_de_copia_desplegada_deniega(guard, tool, arg, cwd):
    d = guard(_ev(tool, arg, cwd))
    assert d.decision is DecisionKind.DENY, (tool, arg)
    assert "deployed copy" in d.reason.lower()


@pytest.mark.parametrize(
    ("tool", "arg", "cwd"),
    [
        ("Bash", "cat ~/AGENTS.md", HOME),
        ("Bash", "grep -n x /c/Users/you/AGENTS.md", HOME),
        ("PowerShell", "Get-Content $env:USERPROFILE\\AGENTS.md", HOME),
        ("Bash", "diff AGENTS.md adapters/AGENTS.md", HOME + "\\harness"),
        ("Bash", "rm AGENTS.md", HOME + "\\harness"),
        ("Bash", "py -c \"print(open(r'C:\\Users\\you\\AGENTS.md').read())\"", HOME),
        ("Write", HOME + "\\harness\\AGENTS.md", HOME),
        ("Write", "AGENTS.md", HOME + "\\harness"),
        ("Bash", "echo x > ~/AGENTS.md.bak", HOME),
        ("Bash", "T=~/AGENTS.md; cat $T", HOME),
    ],
)
def test_lectura_y_otras_rutas_pasan(guard, tool, arg, cwd):
    assert guard(_ev(tool, arg, cwd)).decision is DecisionKind.ALLOW, (tool, arg)

