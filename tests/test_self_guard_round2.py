"""Tarea 20, ronda 2: evasiones de forma normal que la re-revisión en vivo encontró (H1 a H12).

Cada caso falló antes del arreglo, salvo los que deben pasar (vigilan los falsos positivos de cada patrón nuevo)."""

from __future__ import annotations

import base64

import pytest

from harness.governance import guards as G
from harness.governance.guards import make_harness_self_guard, make_prefix_door_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind

CODE = "C:\\src\\harness"
HOME = "C:\\Users\\you"
INTERACTIVE = {"CLAUDE_CODE_ENTRYPOINT": "cli"}
D, A, K = DecisionKind.DENY, DecisionKind.ALLOW, DecisionKind.ASK


def _ev(command: str, *, tool: str = "Bash", cwd: str = "C:\\work\\app") -> HarnessEvent:
    return HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, cwd=cwd, tool_name=tool,
                        tool_input={"command": command}, raw={"permission_mode": "default"})


@pytest.fixture
def guard():
    return make_harness_self_guard(CODE, home=HOME, env=INTERACTIVE)


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-16-le")).decode()


# H1: -EncodedCommand y sus abreviaturas
@pytest.mark.parametrize(("tool", "command", "expected"), [
    ("Bash", f"powershell -EncodedCommand {_b64('Remove-Item -Recurse -Force C:/src/harness')}", D),
    ("PowerShell", f"powershell -enc {_b64('pip uninstall -y harness')}", D),
    ("Bash", f"pwsh -e {_b64('py -m harness install')}", K),
    ("Bash", f"pwsh -NoProfile -ec {_b64('harness uninstall')}", K),
    ("Bash", "powershell -enc !!!no-es-base64!!!", D),
    ("Bash", f"powershell -enc {_b64('Get-Date')}", A),
])
def test_orden_codificada(guard, tool, command, expected):
    d = guard(_ev(command, tool=tool))
    assert d.decision is expected, command
    if "no-es-base64" in command:
        assert "unreadable encoded command" in d.reason


# H2: la coma de un array de PowerShell separa
@pytest.mark.parametrize(("command", "expected"), [
    ("Start-Process powershell -ArgumentList '-c','Remove-Item -Recurse -Force C:\\src\\harness'", D),
    ('Start-Process -FilePath py -ArgumentList "-m","harness","install"', K),
    ("Start-Process pip -ArgumentList 'uninstall','-y','harness'", D),
    ("Start-Process notepad -ArgumentList 'a.txt','b.txt'", A),
])
def test_coma_de_array(guard, command, expected):
    assert guard(_ev(command, tool="PowerShell")).decision is expected, command


# H3: Push-Location y Pop-Location
def test_push_location(guard):
    assert guard(_ev("Push-Location C:\\src; Remove-Item -Recurse harness", tool="PowerShell")).decision is D
    assert guard(_ev("Push-Location C:\\src; Pop-Location; Remove-Item -Recurse harness", tool="PowerShell",
                     cwd="C:\\work\\app")).decision is A


# H4: -Param:valor
@pytest.mark.parametrize("command", [
    "Remove-Item -LiteralPath:C:\\src\\harness -Recurse",
    'Remove-Item -Path:"C:\\src\\harness" -Recurse',
    "Move-Item -Path:C:\\src\\harness -Destination:C:\\old",
    "Set-Location -Path:C:\\src; Remove-Item -Recurse harness",
])
def test_parametro_con_dos_puntos(guard, command):
    assert guard(_ev(command, tool="PowerShell")).decision is D, command


# H5: lo de dentro del paquete harness/
@pytest.mark.parametrize(("tool", "command"), [
    ("Bash", "rm -rf C:/src/harness/harness/*"),
    ("Bash", "rm C:/src/harness/harness/__init__.py"),
    ("Bash", "rm C:/src/harness/harness/__main__.py"),
    ("Bash", "rm C:/src/harness/harness/_hook_entry.py"),
    ("PowerShell", "Remove-Item -Recurse C:\\src\\harness\\harness\\governance"),
    ("Bash", "rm -rf C:/src/harness/harness/tools/*"),
])
def test_dentro_del_paquete(guard, tool, command):
    assert guard(_ev(command, tool=tool)).decision is D, command


@pytest.mark.parametrize("command", [
    "rm -rf C:/src/harness/harness/__pycache__",
    "rm C:/src/harness/harness/hook_cli_old.py",
    "rm C:/src/harness/harness/governance/guards_backup.py",
    "rm -rf C:/src/harness/harness/governance/__pycache__",
])
def test_dentro_del_paquete_lo_suelto_pasa(guard, command):
    assert guard(_ev(command)).decision is A, command


def test_subpaquete_del_disco_cuenta(tmp_path):
    root = tmp_path / "repo"
    (root / "harness" / "nuevo").mkdir(parents=True)
    (root / "harness" / "nuevo" / "__init__.py").write_text("", encoding="utf-8")
    g = make_harness_self_guard(str(root), home=HOME, env=INTERACTIVE)
    assert g(_ev(f"rm -rf {root}\\harness\\nuevo")).decision is D


# H6: la tubería hacia Remove-Item o hacia $_
@pytest.mark.parametrize("command", [
    '"C:\\src\\harness" | Remove-Item -Recurse -Force',
    "Write-Output C:\\src\\harness | Remove-Item -Recurse",
    "gci C:\\src | % { Remove-Item $_.FullName -Recurse -Force }",
    "gci C:\\src\\harness | ForEach-Object { Remove-Item -Recurse $_ }",
    "Get-Item C:\\src\\harness | ForEach-Object { Remove-Item -Recurse $PSItem }",
])
def test_tuberia_hacia_remove_item(guard, command):
    assert guard(_ev(command, tool="PowerShell")).decision is D, command


@pytest.mark.parametrize("command", [
    '"C:\\tmp\\x" | Remove-Item -Recurse',
    "gci C:\\tmp | % { Remove-Item $_.FullName }",
    "gci C:\\src\\harness\\build | Remove-Item -Recurse",
])
def test_tuberia_sin_nada_protegido_pasa(guard, command):
    assert guard(_ev(command, tool="PowerShell")).decision is A, command


# H7: el cd con variables del home
@pytest.mark.parametrize(("tool", "command", "root"), [
    ("Bash", "cd $HOME && rm -rf .harness", CODE),
    ("PowerShell", "cd $HOME\\harness; Remove-Item -Recurse harness", HOME + "\\harness"),
    ("Bash", "rm -rf $USERPROFILE/harness", HOME + "\\harness"),
    ("Bash", "cd ${USERPROFILE} && rm -rf .harness", CODE),
])
def test_cd_con_variables_del_home(tool, command, root):
    g = make_harness_self_guard(root, home=HOME, env=INTERACTIVE)
    assert g(_ev(command, tool=tool)).decision is D, command


def test_userprofile_en_prefix_door():
    pd = make_prefix_door_guard([HOME + "\\AGENTS.md"], home=HOME)
    ev = HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, cwd=HOME, tool_name="Bash",
                      tool_input={"command": "echo x > $USERPROFILE/AGENTS.md"})
    assert pd(ev).decision is D


# H8: nombre @ URL
@pytest.mark.parametrize(("command", "expected"), [
    ('pip install "harness @ git+https://example.com/x/y"', D),
    ("pip install harness@git+https://example.com/x/y", D),
    ("pip install 'harness[dev] @ https://example.com/x/y.zip'", D),
    ('pip install "otro @ git+https://example.com/x/harness"', A),
])
def test_nombre_arroba_url(guard, command, expected):
    assert guard(_ev(command)).decision is expected, command


# H9: robocopy /MIR y /PURGE borran el destino
@pytest.mark.parametrize(("command", "expected"), [
    ("robocopy C:\\empty C:\\src\\harness /MIR", D),
    ("robocopy C:\\empty C:\\src\\harness\\harness /PURGE", D),
    ("robocopy C:\\src\\harness C:\\backup /MIR", A),
    ("robocopy C:\\empty C:\\src\\harness /E", A),
])
def test_robocopy_espejo(guard, command, expected):
    assert guard(_ev(command)).decision is expected, command


# H10: más envoltorios
@pytest.mark.parametrize("command", [
    "nice rm -rf C:\\src\\harness",
    "nice -n 10 rm -rf C:\\src\\harness",
    "timeout 5 rm -rf C:\\src\\harness",
    "timeout -s KILL 5 rm -rf C:\\src\\harness",
    "busybox rm -rf C:\\src\\harness",
    "stdbuf -oL rm -rf C:\\src\\harness",
    "nohup rm -rf C:\\src\\harness",
    "time rm -rf C:\\src\\harness",
])
def test_envoltorios(guard, command):
    assert guard(_ev(command)).decision is D, command


def test_cmd_con_la_orden_pegada(guard):
    assert guard(_ev("cmd /crd /s /q C:\\src\\harness")).decision is D
    assert guard(_ev("cmd /cdir C:\\src\\harness")).decision is A


def test_git_rm_dentro_del_code_root_es_limite_conocido(guard):
    assert guard(_ev("cd C:\\src\\harness && git rm -r harness")).decision is A


# H11: rutas cortas 8.3
def test_ruta_corta(monkeypatch, guard):
    longs = {"c:\\src\\harnes~1": "C:\\src\\harness", "c:\\progra~1\\x": "C:\\Program Files\\x"}
    monkeypatch.setattr(G, "_win_long_path", lambda p: longs.get(p.lower(), p))
    assert guard(_ev("rm -rf C:\\SRC\\HARNES~1")).decision is D
    assert guard(_ev("rm -rf C:\\PROGRA~1\\x")).decision is A


def test_ruta_corta_solo_con_virgulilla(monkeypatch, guard):
    calls = []
    monkeypatch.setattr(G, "_win_long_path", lambda p: calls.append(p) or p)
    guard(_ev("rm -rf C:\\tmp\\x && pip install requests"))
    assert calls == []


# H12: las comillas simples no ejecutan
@pytest.mark.parametrize(("command", "expected"), [
    ("echo '$(pip uninstall -y harness)'", A),
    ("echo '`py -m harness install`'", A),
    ('echo "$(pip uninstall -y harness)"', D),
    ("echo \"a'\" $(pip uninstall -y harness) \"'\"", D),
])
def test_comillas_simples_no_ejecutan(guard, command, expected):
    assert guard(_ev(command)).decision is expected, command
