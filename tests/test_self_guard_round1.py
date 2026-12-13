"""Tarea 20, ronda 1: huecos de `harness_self_guard` que la revisión encontró leyendo el código.

Cada caso falló antes del arreglo (salvo los que deben pasar, que vigilan los falsos positivos de cada patrón nuevo):
`cd` que cambia el cwd, el verbo dentro de `cmd /c`, `bash -c`, `powershell -c`, una tubería o un bloque `{ }`, el
contenido del code_root, otro `harness` instalado desde ruta, rueda o URL, `( … )` tras `echo`, la carpeta
`~/.harness`, `harness install` en cualquier posición, pipx y `uv tool`, comillas, modos y entrypoints permitidos por
lista y `mv -t`."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.governance.guards import make_harness_self_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind

CODE = "C:\\src\\harness"
HOME = "C:\\Users\\you"
INTERACTIVE = {"CLAUDE_CODE_ENTRYPOINT": "cli"}


def _ev(command: str, *, tool: str = "Bash", cwd: str = "C:\\work\\app", mode: str | None = "default") -> HarnessEvent:
    raw = {"permission_mode": mode} if mode is not None else {}
    return HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, cwd=cwd, tool_name=tool,
                        tool_input={"command": command}, raw=raw)


@pytest.fixture
def guard():
    return make_harness_self_guard(CODE, home=HOME, env=INTERACTIVE)


def _tool(command: str) -> str:
    return "PowerShell" if command[:1].isupper() or command.startswith(("sl ", "if (")) else "Bash"


# 1. el cd cambia el cwd de los segmentos que siguen
@pytest.mark.parametrize("command", [
    "cd C:\\src\\harness && pip install -e .",
    "cd C:\\src && rm -rf harness",
    "pushd /c/src && rm -rf harness",
    "chdir C:\\src && rmdir /s /q harness",
    "Set-Location C:\\src; Remove-Item -Recurse harness",
    "sl C:\\src\\harness; pip install -e .",
    "Set-Location -Path C:\\src; Remove-Item -Recurse harness",
])
def test_el_cd_cuenta(guard, command):
    assert guard(_ev(command, tool=_tool(command))).decision is DecisionKind.DENY, command


# 2. el verbo de borrar o mover no tiene por qué ir primero
@pytest.mark.parametrize(("tool", "command"), [
    ("Bash", "cmd /c rd /s /q C:\\src\\harness"),
    ("Bash", 'powershell -c "Remove-Item -Recurse C:\\src\\harness"'),
    ("Bash", 'bash -c "rm -rf /c/src/harness"'),
    ("PowerShell", "Get-ChildItem C:\\src\\harness | Remove-Item -Recurse"),
    ("PowerShell", "if (1) { Remove-Item -Recurse C:\\src\\harness }"),
    ("PowerShell", "pwsh -NoProfile -Command Move-Item C:\\src\\harness C:\\old"),
    ("Bash", 'bash -c "cd /c/src && rm -rf harness"'),
])
def test_el_verbo_en_cualquier_posicion(guard, tool, command):
    assert guard(_ev(command, tool=tool)).decision is DecisionKind.DENY, command


# 3. el contenido del code_root
@pytest.mark.parametrize(("tool", "command"), [
    ("Bash", "rm -rf C:/src/harness/harness"),
    ("Bash", "rm -rf C:/src/harness/*"),
    ("Bash", "rm C:\\src\\harness\\pyproject.toml"),
    ("PowerShell", "Remove-Item C:\\src\\harness\\* -Recurse"),
    ("Bash", "mv C:/src/harness/harness C:/tmp/h"),
])
def test_el_contenido_del_code_root(guard, tool, command):
    assert guard(_ev(command, tool=tool)).decision is DecisionKind.DENY, command


@pytest.mark.parametrize("command", [
    "rm -rf C:/src/harness/.pytest_cache",
    "rm -rf C:/src/harness/build",
    "rm -rf C:/src/harness/tmp_x",
    "rm -rf C:/src/harness/build/*",
    "rm -rf C:/src/harness/harness/__pycache__",
])
def test_temporales_dentro_del_code_root_pasan(guard, command):
    assert guard(_ev(command)).decision is DecisionKind.ALLOW, command


# 4. otro harness desde ruta, rueda o URL
def _project(tmp_path: Path, folder: str, name: str) -> Path:
    p = tmp_path / folder
    p.mkdir()
    (p / "pyproject.toml").write_text(f'[project]\nname = "{name}"\nversion = "0.1"\n', encoding="utf-8")
    return p


def test_clon_de_harness_por_su_pyproject(guard, tmp_path):
    clon = _project(tmp_path, "clon-de-harness", "harness")
    d = guard(_ev(f"pip install -e {clon}"))
    assert d.decision is DecisionKind.DENY
    assert "harness" in d.reason


def test_otro_proyecto_por_su_pyproject_pasa(guard, tmp_path):
    otro = _project(tmp_path, "harness", "otro")  # la carpeta se llama harness, el paquete no
    assert guard(_ev(f"pip install -e {otro}")).decision is DecisionKind.ALLOW
    assert guard(_ev("pip install -e .", cwd=str(otro))).decision is DecisionKind.ALLOW


@pytest.mark.parametrize("command", [
    "pip install ./dist/harness-1.0-py3-none-any.whl",
    "pip install C:\\tmp\\harness-0.3.tar.gz",
    "pip install git+https://example.com/x/harness.git",
    "pip install git+https://example.com/x/harness.git@main",
    "pip install 'git+ssh://git@example.com/x/repo.git#egg=harness'",
    "pip install https://example.com/x/harness-1.0.zip",
    "pip install -e C:\\no\\existe\\harness",
])
def test_otro_harness_por_nombre_de_fichero_o_url(guard, command):
    assert guard(_ev(command)).decision is DecisionKind.DENY, command


@pytest.mark.parametrize("command", [
    "pip install ./dist/otro-1.0-py3-none-any.whl",
    "pip install git+https://example.com/x/harness-utils.git",
    "pip install git+https://example.com/harness/otro.git",
    "pip install -e C:\\no\\existe\\otro",
])
def test_otros_ficheros_y_urls_pasan(guard, command):
    assert guard(_ev(command)).decision is DecisionKind.ALLOW, command


# 5. ( … ) tras echo se ejecuta
@pytest.mark.parametrize(("tool", "command", "expected"), [
    ("Bash", "echo 'py -m harness install' $(date)", DecisionKind.ASK),  # como antes: `$(` en la orden
    ("Bash", "echo 'pip uninstall -y harness' | sh", DecisionKind.DENY),  # el texto de un echo con tubería
    ("Bash", 'eval "pip uninstall -y harness"', DecisionKind.DENY),
    ("PowerShell", "iex 'py -m harness uninstall'", DecisionKind.ASK),
    ("PowerShell", "echo (pip uninstall -y harness)", DecisionKind.DENY),
    ("PowerShell", "Write-Output (py -m harness install)", DecisionKind.ASK),
    ("Bash", "echo $(pip uninstall -y harness)", DecisionKind.DENY),
    ("Bash", "echo `py -m harness uninstall`", DecisionKind.ASK),
])
def test_parentesis_tras_echo_se_ejecuta(guard, tool, command, expected):
    assert guard(_ev(command, tool=tool)).decision is expected, command


@pytest.mark.parametrize(("tool", "command"), [
    ("PowerShell", "echo (Get-Date)"),
    ("Bash", "echo 'py -m harness install (later)'"),
    ("Bash", 'echo "then run pip uninstall harness (not now)"'),
])
def test_parentesis_sin_nada_protegido_pasa(guard, tool, command):
    assert guard(_ev(command, tool=tool)).decision is DecisionKind.ALLOW, command


# 6. la carpeta ~/.harness
@pytest.mark.parametrize(("tool", "command"), [
    ("Bash", "mv ~/.harness ~/x"),
    ("Bash", "rm -rf ~/.harness"),
    ("Bash", "rm ~/.harness/config.*"),
    ("Bash", "mv C:/tmp/h ~/.harness"),
    ("Bash", "cp -r C:/tmp/h ~/.harness"),
    ("PowerShell", "Remove-Item -Recurse $HOME\\.harness"),
    ("PowerShell", "Move-Item C:\\tmp\\h $env:USERPROFILE\\.harness"),
    ("Bash", "rm -rf ~/.harness/*"),
])
def test_carpeta_de_config_protegida(guard, tool, command):
    d = guard(_ev(command, tool=tool))
    assert d.decision is DecisionKind.DENY, command
    assert ".harness" in d.reason


@pytest.mark.parametrize(("tool", "command"), [
    ("Bash", "cat ~/.harness/config.toml"),
    ("Bash", "ls ~/.harness"),
    ("PowerShell", "Get-Content ~/.harness/config.toml"),
    ("Bash", "cp ~/.harness/config.toml C:/tmp/backup.toml"),
    ("Bash", "mv ~/x ~/y"),
    ("Bash", "rm -rf ~/.harness-old"),
])
def test_leer_la_carpeta_de_config_pasa(guard, tool, command):
    assert guard(_ev(command, tool=tool)).decision is DecisionKind.ALLOW, command


# 7. harness install en cualquier posición
@pytest.mark.parametrize(("tool", "command"), [
    ("Bash", "cmd /c harness install"),
    ("Bash", 'powershell -c "harness install"'),
    ("Bash", "uvx harness install"),
    ("Bash", "py C:\\src\\harness\\harness\\__main__.py install"),
    ("Bash", "py -c \"from harness.__main__ import main; main(['install'])\""),
    ("PowerShell", "Start-Process py -ArgumentList '-m harness uninstall'"),
])
def test_install_en_cualquier_posicion_pide(guard, tool, command):
    assert guard(_ev(command, tool=tool)).decision is DecisionKind.ASK, command


@pytest.mark.parametrize("command", [
    'rg -n "harness install" docs',
    "py C:\\src\\harness\\scripts\\tool.py install",
    "py -c \"import harness; print(harness.__file__)\"",
    "git -C C:\\src\\harness status",
])
def test_menciones_de_install_pasan(guard, command):
    assert guard(_ev(command)).decision is DecisionKind.ALLOW, command


# 8. pipx, uv tool y uninstall -r
def test_pipx_y_uv_tool(guard):
    for command in ("pipx uninstall harness", "uv tool uninstall harness", "pipx reinstall harness"):
        assert guard(_ev(command)).decision is DecisionKind.DENY, command
    assert guard(_ev("pipx uninstall black")).decision is DecisionKind.ALLOW


def test_uninstall_con_lista(guard, tmp_path):
    con = tmp_path / "con.txt"
    con.write_text("requests\nHarness==0.2\n", encoding="utf-8")
    sin = tmp_path / "sin.txt"
    sin.write_text("requests\n# harness\n", encoding="utf-8")
    assert guard(_ev(f"pip uninstall -y -r {con}")).decision is DecisionKind.DENY
    assert guard(_ev(f"pip uninstall --requirement={con}")).decision is DecisionKind.DENY
    assert guard(_ev("pip uninstall -r C:\\no\\existe\\lista.txt")).decision is DecisionKind.DENY
    assert guard(_ev(f"pip uninstall -y -r {sin}")).decision is DecisionKind.ALLOW
    assert guard(_ev("pip install -r requirements.txt", cwd=CODE)).decision is DecisionKind.ALLOW


# 9. comillas
def test_comillas_dentro_de_la_palabra(guard):
    assert guard(_ev('pip uninstall har""ness')).decision is DecisionKind.DENY
    assert guard(_ev("pip uninstall 'harn'ess")).decision is DecisionKind.DENY


def test_code_root_con_espacios():
    g = make_harness_self_guard("C:\\Users\\you Doe\\harness", home=HOME, env=INTERACTIVE)
    assert g(_ev('pip install -e "C:\\Users\\you Doe\\harness"')).decision is DecisionKind.DENY
    assert g(_ev('rm -rf "C:\\Users\\you Doe\\harness"')).decision is DecisionKind.DENY
    assert g(_ev('rm -rf "C:\\Users\\you Doe\\harness\\build"')).decision is DecisionKind.ALLOW


# 11. lista de modos y entrypoints con persona
@pytest.mark.parametrize("mode", ["auto", "weird", None, ""])
def test_modo_fuera_de_la_lista_niega(guard, mode):
    assert guard(_ev("py -m harness install", mode=mode)).decision is DecisionKind.DENY


@pytest.mark.parametrize(("entry", "expected"), [
    ("cli", DecisionKind.ASK),
    ("claude-desktop", DecisionKind.ASK),
    ("sdk-cli", DecisionKind.DENY),
    ("sdk-py", DecisionKind.DENY),
    ("", DecisionKind.DENY),
    ("something-new", DecisionKind.DENY),
])
def test_entrypoint_por_lista(entry, expected):
    g = make_harness_self_guard(CODE, home=HOME, env={"CLAUDE_CODE_ENTRYPOINT": entry})
    assert g(_ev("py -m harness install")).decision is expected, entry


# 14. mv -t
def test_mv_con_destino_primero(guard):
    assert guard(_ev("mv -t C:\\tmp C:\\src\\harness")).decision is DecisionKind.DENY
    assert guard(_ev("mv --target-directory=C:\\tmp C:\\src\\harness")).decision is DecisionKind.DENY
    assert guard(_ev("mv -t C:\\tmp C:\\src\\harness\\build")).decision is DecisionKind.ALLOW


# Lo que debe seguir pasando con cada patrón nuevo
@pytest.mark.parametrize(("tool", "command", "cwd"), [
    ("Bash", "cd C:\\work\\other && pip install -e .", "C:\\work\\app"),
    ("Bash", "cd C:\\src\\harness && rm -rf build", "C:\\work\\app"),
    ("Bash", "cd C:\\src\\harness && git rm -r --cached .", "C:\\work\\app"),
    ("PowerShell", "Remove-Item -Recurse $env:TEMP\\x", "C:\\work\\app"),
    ("PowerShell", "Get-ChildItem C:\\tmp | Remove-Item -Recurse", "C:\\work\\app"),
    ("Bash", "cmd /c dir C:\\src\\harness", "C:\\work\\app"),
    ("Bash", 'bash -c "ls /c/src/harness"', "C:\\work\\app"),
    ("PowerShell", "if (1) { Remove-Item -Recurse C:\\tmp\\x }", "C:\\work\\app"),
    ("Bash", "cd C:\\src && docker rm harness", "C:\\work\\app"),
])
def test_patrones_nuevos_sin_falsos_positivos(guard, tool, command, cwd):
    assert guard(_ev(command, tool=tool, cwd=cwd)).decision is DecisionKind.ALLOW, command
