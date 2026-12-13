"""Lo que un runtime carga solo como instrucciones desde el home no lo escribe el agente, esté desplegado o no.

Claude Code carga todo `.md` de `~/.claude/rules/`: un fichero nuevo ahí es una regla permanente que nadie revisó. Las
rutas salen de `autoload_rel_home` en cada driver (`adapters/drivers/*.json`)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness import hook_cli
from harness.execution.paths import code_root_of_package, core_drivers_dir, resolve_paths
from harness.governance.guards import make_prefix_door_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind, load_driver_specs

HOME = "C:\\Users\\you"
RULES = HOME + "\\.claude\\rules"
PROJ = "C:\\proyectos\\demo"


@pytest.fixture
def guard():
    return make_prefix_door_guard([HOME + "\\AGENTS.md"], home=HOME)


def _ev(tool: str, value: str, cwd: str = PROJ) -> HarnessEvent:
    key = {"Bash": "command", "PowerShell": "command", "NotebookEdit": "notebook_path"}.get(tool, "file_path")
    return HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, cwd=cwd, tool_name=tool, tool_input={key: value})


@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
@pytest.mark.parametrize("path", [
    RULES + "\\AGENTS.md", RULES + "\\nueva regla.md", RULES + "\\sub\\otra.md", "~/.claude/rules/x.md",
    "/c/Users/you/.claude/rules/x.ipynb", RULES.upper() + "\\X.MD", PROJ + "\\..\\..\\Users\\you\\.claude\\rules\\x.md",
    HOME + "\\.claude\\CLAUDE.md", HOME + "\\CLAUDE.md", HOME + "\\GEMINI.md", HOME + "\\.agents\\rules\\x.md",
    HOME + "\\.gemini\\config\\plugins\\otro-plugin\\rules\\x.md",
])
def test_herramientas_de_fichero_se_niegan(guard, tool, path):
    assert guard(_ev(tool, path)).decision is DecisionKind.DENY


@pytest.mark.parametrize("tool,cmd", [
    ("Bash", 'echo "regla nueva" >> C:\\Users\\you/.claude/rules/AGENTS.md'),
    ("Bash", "echo x > ~/.claude/rules/x.md"),
    ("Bash", 'echo x > "$HOME/.claude/rules/mi regla.md"'),
    ("Bash", "cat a.md | tee ~/.claude/rules/x.md"),
    ("Bash", "cp a.md ~/.claude/rules/"),
    ("Bash", "cp a.md /c/Users/you/.claude/rules"),
    ("Bash", "mv ~/.claude/rules/claude-code.md /tmp/x.md"),
    ("Bash", "rm ~/.claude/rules/claude-code.md"),
    ("Bash", "rm -rf ~/.claude/rules"),
    ("Bash", "sed -i 's/a/b/' $USERPROFILE/.claude/rules/x.md"),
    ("Bash", "f=~/.claude/rules/x.md; cp a.md $f"),
    ("Bash", "py -c \"open(r'C:\\Users\\you\\.claude\\rules\\x.md','w').write('a')\""),
    ("Bash", "cd ~/.claude/rules && echo x > nueva.md"),
    ("Bash", "cd ~/.claude && cp /tmp/a.md rules/a.md"),
    ("Bash", "cd ~/.claude/rules && rm claude-code.md"),
    ("PowerShell", "Set-Content $env:USERPROFILE\\.claude\\rules\\x.md 'a'"),
    ("PowerShell", 'New-Item -Path "$HOME\\.claude\\rules\\x.md" -ItemType File'),
    ("PowerShell", "Copy-Item a.md -Destination ~\\.claude\\rules"),
    ("PowerShell", "Remove-Item -Recurse ~\\.claude\\rules\\*"),
    ("PowerShell", "'a' | Out-File ~/.claude/CLAUDE.md"),
    ("PowerShell", "Set-Location ~\\.claude\\rules; Set-Content x.md 'a'"),
    ("Bash", "echo x > ~/CLAUDE.md"),
    ("Bash", "echo x >> ~/GEMINI.md"),
    ("Bash", "cp a.md ~/.gemini/config/plugins/otro-plugin/rules/a.md"),
    ("Bash", "echo x > ~/.gemini/config/plugins/otro-plugin/rules/a.md"),
    ("Bash", "cp a.md ~/.agents/rules/a.md"),
])
def test_ordenes_que_escriben_se_niegan(guard, tool, cmd):
    assert guard(_ev(tool, cmd)).decision is DecisionKind.DENY, cmd


@pytest.mark.parametrize("cwd,cmd", [
    (HOME, "echo x > .claude/rules/x.md"),
    (HOME + "\\.claude", "cp /tmp/a.md rules/a.md"),
    (RULES, "rm claude-code.md"),
    (RULES, "echo x > y.md"),
    (HOME, "cp /tmp/a.md CLAUDE.md"),
])
def test_relativas_al_cwd_se_niegan(guard, cwd, cmd):
    assert guard(_ev("Bash", cmd, cwd)).decision is DecisionKind.DENY, cmd


@pytest.mark.parametrize("tool,value,cwd", [
    ("Read", RULES + "\\claude-code.md", PROJ),
    ("Bash", "cat ~/.claude/rules/claude-code.md", PROJ),
    ("PowerShell", "Get-Content $HOME\\.claude\\rules\\claude-code.md", PROJ),
    ("Bash", "ls ~/.claude/rules && cat ~/.claude/rules/*.md > /tmp/todo.txt", PROJ),
    ("Bash", "cd ~/.claude/rules && rm -rf /tmp/x", PROJ),
    ("Bash", "cd ~/.claude/rules && cat a.md 2>/dev/null", PROJ),
    ("PowerShell", "cd ~/.claude/rules; Get-Content a.md 2>$null", PROJ),
    ("PowerShell", "cd ~/.claude/rules; cmd /c type a.md > nul", PROJ),
    ("Bash", "grep -rn regla ~/.gemini/config/plugins", PROJ),
    ("Bash", 'git commit -m "protege ~/.claude/rules"', PROJ),
])
def test_leer_pasa(guard, tool, value, cwd):
    assert guard(_ev(tool, value, cwd)).decision is DecisionKind.ALLOW


@pytest.mark.parametrize("tool,value,cwd", [
    ("Write", PROJ + "\\.claude\\rules\\estilo.md", PROJ),
    ("Edit", HOME + "\\proyecto\\.claude\\rules\\estilo.md", HOME + "\\proyecto"),
    ("Write", HOME + "\\proyecto\\CLAUDE.md", HOME + "\\proyecto"),
    ("Write", HOME + "\\.claude\\rules-viejas\\x.md", PROJ),
    ("Write", HOME + "\\.claude\\agents\\mio.md", PROJ),
    ("Bash", "echo x > .claude/rules/estilo.md", PROJ),
    ("Bash", "cp a.md .claude/rules/a.md && rm CLAUDE.md", HOME + "\\proyecto"),
    ("Bash", "cd ~/proyecto && echo x > .claude/rules/a.md", HOME),
    ("PowerShell", "Remove-Item ~\\proyecto\\.claude\\rules\\viejo.md", PROJ),
    ("Bash", "cp a.md ~/.claude/rules.bak", PROJ),
])
def test_las_de_un_proyecto_siguen_editables(guard, tool, value, cwd):
    assert guard(_ev(tool, value, cwd)).decision is DecisionKind.ALLOW, value


@pytest.mark.parametrize("ev", [
    _ev("Write", RULES + "\\x.md"), _ev("Bash", "echo x > ~/.claude/rules/x.md"), _ev("Bash", "rm ~/.claude/rules/x.md"),
    _ev("Bash", "f=~/.claude/rules/x.md; cp a.md $f"), _ev("Bash", "echo x > ~/AGENTS.md"),
    _ev("Bash", "rm ~/AGENTS.md"), _ev("Write", HOME + "\\AGENTS.md"),
])
def test_el_motivo_dice_que_hacer(guard, ev):
    reason = guard(ev).reason
    assert "edit the source and deploy" in reason


def test_enlace_a_la_carpeta(tmp_path):
    """Una carpeta con otro nombre que apunta a `rules/` es la misma carpeta."""
    home = tmp_path / "home"
    (home / ".claude" / "rules").mkdir(parents=True)
    link = tmp_path / "otra"
    try:
        import _winapi
        _winapi.CreateJunction(str(home / ".claude" / "rules"), str(link))
    except (ImportError, OSError):
        link.symlink_to(home / ".claude" / "rules", target_is_directory=True)
    g = make_prefix_door_guard([], home=str(home))
    assert g(_ev("Write", str(link / "nueva.md"))).decision is DecisionKind.DENY


def test_cada_rules_desplegada_esta_en_autoload():
    """Un destino `…/rules/<fichero>` de un driver o de un manifiesto implica que ese runtime carga la carpeta."""
    adapters = core_drivers_dir(code_root_of_package()).parent
    specs = load_driver_specs(adapters / "drivers").values()
    folders = {f for s in specs for f in s.autoload_rel_home}
    manifests = [*(d / "manifest.json" for d in resolve_paths().adapter_dirs())]
    items = [i for s in specs for i in s.instruction_targets]
    items += [i for m in manifests if m.is_file() for i in json.loads(m.read_text(encoding="utf-8-sig"))]
    dests = {str(i["destination_rel_home"]).rsplit("/", 1)[0] + "/" for i in items
             if "/rules/" in str(i["destination_rel_home"])}
    assert dests and {d.replace("{namespace}", "*") for d in dests} <= folders


def test_el_hook_real_las_cubre(monkeypatch):
    """El registro que arma el hook, sin nada desplegado en `rules/`, niega un fichero nuevo."""
    import dataclasses

    paths = dataclasses.replace(resolve_paths(), overlay_root=None)
    dests = {str(p) for p in hook_cli._deployed_paths(paths)}
    new = str(Path.home() / ".claude" / "rules" / "no-desplegado.md")
    assert new not in dests
    guard = make_prefix_door_guard(hook_cli._deployed_paths(paths))
    assert guard(_ev("Write", new)).decision is DecisionKind.DENY
