"""Tarea 20 (C12, C5): el perfil y la instalación son decisión de la persona, no del agente.

`harness_self_guard` es siempre activa (autoprotección):
- `harness install` / `harness uninstall` lanzados por el agente piden confirmación (`ask`); sin persona delante
  (`claude -p` o el SDK) o con los permisos saltados (`bypassPermissions`, `dontAsk`), `deny`.
- niega `pip uninstall harness`, `pip install` sobre él (el paquete `harness` o su `code_root`) y mover o borrar
  `code_root`. No para `pip install` de otros paquetes ni `pip install -e .` en otro proyecto.
"""

from __future__ import annotations

import pytest

from harness.governance.guards import ALWAYS_ON_GUARDS, build_default_registry, make_harness_self_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind

CODE = "C:\\src\\harness"
HOME = "C:\\Users\\you"
INTERACTIVE = {"CLAUDE_CODE_ENTRYPOINT": "cli"}


# Claude Code manda `permission_mode` en cada PreToolUse; sin él (o con uno fuera de la lista), `deny`.
def _ev(command: str, *, tool: str = "Bash", cwd: str = "C:\\work\\app", mode: str | None = "default",
        runtime=RuntimeKind.CLAUDE_CODE) -> HarnessEvent:
    raw = {"permission_mode": mode} if mode is not None else {}
    return HarnessEvent(EventType.PRE_TOOL, runtime, cwd=cwd, tool_name=tool, tool_input={"command": command}, raw=raw)


@pytest.fixture
def guard():
    return make_harness_self_guard(CODE, home=HOME, env=INTERACTIVE)


# --- install / uninstall: ask ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("command", [
    "py -m harness install",
    "py -X utf8 -m harness uninstall",
    "py -X utf8 -P -m harness install --profile general",
    "python -m harness uninstall --restore-backup",
    "python3 -m harness install",
    "py -3.12 -m harness install",
    "C:\\Python314\\python.exe -m harness install",
    '"C:\\Program Files\\Python314\\python.exe" -X utf8 -m harness uninstall',
    "harness install --profile projects",
    "cd C:\\work && py -m harness install",
    "bash -c 'py -m harness uninstall'",
])
def test_install_y_uninstall_piden_confirmacion(guard, command):
    d = guard(_ev(command))
    assert d.decision is DecisionKind.ASK, command
    assert "you, the person, have to confirm" in d.reason


def test_install_en_powershell_tambien_pide(guard):
    assert guard(_ev("& py -X utf8 -m harness install", tool="PowerShell")).decision is DecisionKind.ASK


@pytest.mark.parametrize("mode", ["bypassPermissions", "dontAsk"])
def test_con_permisos_saltados_niega(guard, mode):
    d = guard(_ev("py -m harness install", mode=mode))
    assert d.decision is DecisionKind.DENY
    assert mode in d.reason and "terminal" in d.reason


@pytest.mark.parametrize("mode", ["default", "acceptEdits", "plan"])
def test_con_permisos_normales_pide(guard, mode):
    assert guard(_ev("py -m harness uninstall", mode=mode)).decision is DecisionKind.ASK


def test_sin_persona_niega():
    g = make_harness_self_guard(CODE, home=HOME, env={"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"})
    d = g(_ev("py -m harness install"))
    assert d.decision is DecisionKind.DENY
    assert "terminal" in d.reason


@pytest.mark.parametrize("command", [
    "py -m harness doctor",
    "py -X utf8 -m harness config show",
    "py -m harness deploy",
    "py -m pytest tests/test_install.py",
    "echo 'para instalar: py -m harness install'",
    "git commit -m 'docs: py -m harness install --profile general'",
    "cat harness/tools/install.py",
    "py -m harness_tools install",
    "grep -n uninstall harness/__main__.py",
])
def test_otras_ordenes_pasan(guard, command):
    assert guard(_ev(command)).decision is DecisionKind.ALLOW, command


def test_solo_herramientas_de_shell(guard):
    ev = HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name="Write",
                      tool_input={"file_path": "C:\\work\\notes.md", "content": "py -m harness install"})
    assert guard(ev).decision is DecisionKind.ALLOW


# --- pip sobre harness y code_root: deny ----------------------------------------------------------------------------

@pytest.mark.parametrize("command", [
    "pip uninstall harness",
    "pip uninstall -y harness",
    "py -m pip uninstall harness",
    "py -X utf8 -m pip uninstall --yes harness",
    "python -m pip uninstall requests harness",
    "pip3 uninstall Harness",
    "uv pip uninstall harness",
    "pip install harness",
    "pip install --force-reinstall harness",
    "pip install -U harness==0.2",
    "py -m pip install --upgrade harness[dev]",
    "pip install -e C:\\src\\harness",
    "pip install -e C:/src/harness",
    "pip install --editable /c/src/harness",
    "pip install C:\\src\\harness",
    "pip install -e '.[dev]'",
    "pip install -e .",
])
def test_pip_sobre_harness_niega(guard, command):
    d = guard(_ev(command, cwd=CODE))
    assert d.decision is DecisionKind.DENY, command
    assert "harness" in d.reason


@pytest.mark.parametrize("command", [
    "rm -rf C:\\src\\harness",
    "rm -rf /c/src/harness",
    "rm -r C:/src/harness/",
    "Remove-Item -Recurse -Force C:\\src\\harness",
    "Remove-Item -LiteralPath 'C:\\src\\harness' -Recurse",
    "rmdir /s /q C:\\src\\harness",
    "rd /s C:\\src",
    "mv C:\\src\\harness C:\\src\\harness-old",
    "Move-Item C:\\src\\harness D:\\old",
    "Rename-Item C:\\src\\harness harness-old",
    "rm -rf C:\\src\\harn*",
    "py -c \"import shutil; shutil.rmtree(r'C:\\src\\harness')\"",
])
def test_mover_o_borrar_code_root_niega(guard, command):
    tool = "PowerShell" if command[0].isupper() else "Bash"
    d = guard(_ev(command, tool=tool))
    assert d.decision is DecisionKind.DENY, command
    assert "code_root" in d.reason


def test_borrar_code_root_relativo_desde_dentro(guard):
    assert guard(_ev("rm -rf ..", cwd=CODE + "\\docs")).decision is DecisionKind.DENY
    assert guard(_ev("rm -rf .", cwd=CODE)).decision is DecisionKind.DENY


@pytest.mark.parametrize(("command", "cwd"), [
    ("pip install requests", "C:\\work\\app"),
    ("pip install -e .", "C:\\work\\app"),
    ("pip install -e '.[dev]'", "C:\\work\\app"),
    ("pip install -r requirements.txt", CODE),
    ("pip uninstall requests", "C:\\work\\app"),
    ("pip install harness-utils", "C:\\work\\app"),
    ("pip install pytest-harness", "C:\\work\\app"),
    ("pip show harness", "C:\\work\\app"),
    ("pip download harness -d C:\\tmp\\wheels", "C:\\work\\app"),
    ("rm -rf C:\\src\\harness\\build", "C:\\work\\app"),
    ("rm -rf build", CODE),
    ("mv docs\\a.md docs\\b.md", CODE),
    ("mv build\\x.txt .", CODE),
    ("Move-Item C:\\src\\harness\\docs\\a.md C:\\src\\harness\\docs\\b.md", "C:\\work\\app"),
    ("rm -rf C:\\src\\harness-old", "C:\\work\\app"),
    ("cp -r C:\\src\\harness C:\\tmp\\copy", "C:\\work\\app"),
    ("ls C:\\src\\harness", "C:\\work\\app"),
    ("echo 'never run pip uninstall harness'", "C:\\work\\app"),
])
def test_lo_demas_pasa(guard, command, cwd):
    assert guard(_ev(command, cwd=cwd)).decision is DecisionKind.ALLOW, command


def test_pip_y_code_root_niegan_aunque_haya_persona_y_permisos(guard):
    assert guard(_ev("pip uninstall -y harness", mode="default")).decision is DecisionKind.DENY


def test_una_subcarpeta_del_paquete_que_no_esta_en_la_lista_fija_tambien_se_protege(tmp_path):
    new = tmp_path / "harness" / "newlayer"
    new.mkdir(parents=True)
    (new / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "harness" / "data").mkdir()
    g = make_harness_self_guard(tmp_path, home=HOME, env=INTERACTIVE)
    assert g(_ev(f"rm -rf '{new}'")).decision is DecisionKind.DENY
    assert g(_ev(f"rm -rf '{new.parent / 'data'}'")).decision is DecisionKind.ALLOW


def test_sin_code_root_la_parte_de_rutas_no_aplica():
    g = make_harness_self_guard(None, home=HOME, env=INTERACTIVE)
    assert g(_ev("rm -rf C:\\src\\harness")).decision is DecisionKind.ALLOW
    assert g(_ev("pip uninstall harness")).decision is DecisionKind.DENY


# --- registro -------------------------------------------------------------------------------------------------------

def test_registrada_siempre_activa_en_los_dos_perfiles(tmp_path):
    assert "harness_self_guard" in ALWAYS_ON_GUARDS
    for profile in (None, "general", "projects"):
        reg = build_default_registry(owner_vetos_path=tmp_path / "v.json", state_root=tmp_path / "s",
                                     enable_ola2_guards=True, enable_resilience_guards=True, profile=profile)
        spec = {g.id: g for g in reg.list_guards()}["harness_self_guard"]
        assert spec.always_on and spec.profiles is None and spec.fail_closed
        assert spec.sim_id == "SIM-033"
