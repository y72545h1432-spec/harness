"""DEC-084: confirm_guard deja borrar dentro de un repo git lo recuperable (rastreado sin cambios) o lo regenerable
(carpetas de salida conocidas, ignoradas o sin rastrear). Lo demás fuera de temp y el git destructivo siguen negados."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from harness.governance.guards import make_confirm_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _make_repo(name: str) -> Path:
    # Fuera de cualquier marcador de temp para que no lo salve la vía vieja de `_is_temp_path`.
    root = Path.home() / ".harness-test-repos" / name
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@t")
    _git(root, "config", "user.name", "t")
    (root / ".gitignore").write_text("build/\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs" / "n.md").write_text("n\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")
    (root / "src" / "__pycache__").mkdir()
    (root / "src" / "__pycache__" / "a.pyc").write_bytes(b"\0")
    (root / "build").mkdir()
    (root / "build" / "out.bin").write_bytes(b"\0")
    return root


def _drop_repo(root: Path) -> None:
    """Quita el repo de prueba en Windows, Linux y macOS. Git deja sus objetos de solo lectura, y en Windows eso para a
    `rmtree`: se les quita la marca y se reintenta."""
    def writable(func, path, _exc):
        os.chmod(path, stat.S_IWRITE)
        func(path)

    if root.exists():
        shutil.rmtree(root, onexc=writable)


def test_drop_repo_no_necesita_cmd(monkeypatch):
    """En Linux y macOS no hay `cmd`: el repo de prueba se quita igual, con los objetos de git que quedan de solo lectura."""
    root = _make_repo(f"drop-{os.getpid()}")
    real = subprocess.run

    def no_cmd(args, *a, **kw):
        if args and str(args[0]).lower() in ("cmd", "cmd.exe"):
            raise FileNotFoundError(args[0])
        return real(args, *a, **kw)

    monkeypatch.setattr(subprocess, "run", no_cmd)
    _drop_repo(root)
    assert not root.exists()


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = _make_repo(tmp_path.name)
    yield root
    _drop_repo(root)


@pytest.fixture(scope="module")
def ro_repo() -> Path:
    """El mismo repo para las pruebas que solo preguntan a la guarda (nada se ejecuta, nadie lo cambia)."""
    root = _make_repo(f"ro-{os.getpid()}")
    yield root
    _drop_repo(root)


def _decide(cwd: Path, cmd: str, tool: str = "Bash") -> DecisionKind:
    guard = make_confirm_guard(state_root=cwd / ".state-unused")
    ev = HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, cwd=str(cwd), tool_name=tool,
                      tool_input={"command": cmd})
    return guard(ev).decision


@pytest.mark.parametrize("cmd", [
    "rm -rf src/__pycache__",
    "rm -rf build",
    "rm -rf build src/__pycache__",
    "rm -rf docs",  # rastreado y sin cambios: git lo devuelve
])
def test_permite_lo_recuperable_o_regenerable(repo: Path, cmd: str) -> None:
    assert _decide(repo, cmd) is DecisionKind.ALLOW


def test_permite_powershell_con_ruta_absoluta(repo: Path) -> None:
    cmd = f'Remove-Item -Recurse -Force "{repo / "src" / "__pycache__"}"'
    assert _decide(repo.parent, cmd, "PowerShell") is DecisionKind.ALLOW


def test_niega_lo_rastreado_con_cambios(repo: Path) -> None:
    (repo / "docs" / "n.md").write_text("cambio\n", encoding="utf-8")
    assert _decide(repo, "rm -rf docs") is DecisionKind.DENY


def test_niega_lo_no_rastreado_que_no_es_salida(repo: Path) -> None:
    (repo / "notas").mkdir()
    (repo / "notas" / "x.txt").write_text("x", encoding="utf-8")
    assert _decide(repo, "rm -rf notas") is DecisionKind.DENY


def test_niega_carpeta_de_salida_con_rastreado_modificado(repo: Path) -> None:
    (repo / "dist").mkdir()
    (repo / "dist" / "keep.txt").write_text("v1", encoding="utf-8")
    _git(repo, "add", "-f", "dist/keep.txt")
    _git(repo, "commit", "-qm", "dist")
    (repo / "dist" / "keep.txt").write_text("v2", encoding="utf-8")
    assert _decide(repo, "rm -rf dist") is DecisionKind.DENY


@pytest.mark.parametrize("cmd", ["rm -rf .", "rm -rf .git", "rm -rf *", "rm -rf $X", "rm -rf", "rm -rf ../"])
def test_niega_raiz_git_comodines_y_variables(repo: Path, cmd: str) -> None:
    assert _decide(repo, cmd) is DecisionKind.DENY


def test_niega_ruta_relativa_tras_cd(repo: Path) -> None:
    assert _decide(repo, "cd otro && rm -rf docs") is DecisionKind.DENY


def test_niega_fuera_de_repo(tmp_path: Path) -> None:
    home_dir = Path.home() / ".harness-test-norepo"
    home_dir.mkdir(exist_ok=True)
    (home_dir / "build").mkdir(exist_ok=True)
    try:
        assert _decide(home_dir, "rm -rf build") is DecisionKind.DENY
    finally:
        _drop_repo(home_dir)


def test_variable_asignada_a_temp_en_el_mismo_comando_pasa(repo: Path) -> None:
    import tempfile
    t = Path(tempfile.gettempdir()) / "harness-sim-x"
    assert _decide(repo, f"S={t.as_posix()} && rm -rf $S/sub") is DecisionKind.ALLOW
    assert _decide(repo, f'$S = "{t}"; Remove-Item -Recurse -Force "$S\\sub"', "PowerShell") is DecisionKind.ALLOW


def test_variable_sin_asignar_o_fuera_de_temp_se_niega(repo: Path) -> None:
    assert _decide(repo, "rm -rf $NOPE/x") is DecisionKind.DENY
    assert _decide(repo, f"S={Path.home().as_posix()} && rm -rf $S/x") is DecisionKind.DENY
    assert _decide(repo, "rm -rf build /c/Users/you") is DecisionKind.DENY


@pytest.mark.parametrize("cmd", [
    "git reset --hard", "git push --force", "git clean -fd", "git branch -D x", "git checkout -- .",
    "git stash drop",
])
def test_git_destructivo_sigue_negado_dentro_del_repo(repo: Path, cmd: str) -> None:
    assert _decide(repo, cmd) is DecisionKind.DENY


# --- Cada destino se juzga por sí mismo, esté donde esté la orden y en el orden que vayan sus opciones ----------------

OUTSIDE = "~/notas"


@pytest.mark.parametrize("cmd", [
    f"rm -f -r {OUTSIDE}",
    f"rm -v -f -r {OUTSIDE}",
    f"rm --recursive --force {OUTSIDE}",
    f"rm --force --recursive {OUTSIDE}",
    f"rm {OUTSIDE} -rf",
    f"rm -R {OUTSIDE}",
    f"sudo rm -rf {OUTSIDE}",
    f"sudo -u root rm -rf {OUTSIDE}",
    f"/bin/rm -rf {OUTSIDE}",
    f"DEBUG=1 rm -rf {OUTSIDE}",
    f"nohup rm -rf {OUTSIDE} &",
    f"! rm -rf {OUTSIDE}",
    f"if rm -rf {OUTSIDE}; then echo ya; fi",
    f"echo hola\nrm -rf {OUTSIDE}",
    f"echo hola && \\\n  rm -rf {OUTSIDE}",
    f"rm \\\n  -rf {OUTSIDE}",
    f"{{ rm -rf {OUTSIDE}; }}",
    f"if [ -d x ]; then rm -rf {OUTSIDE}; fi",
    f"for d in {OUTSIDE} docs; do rm -rf $d; done",
    f"echo $(rm -rf {OUTSIDE})",
    f"echo `rm -rf {OUTSIDE}`",
    f'bash -c "cd / && rm -rf {OUTSIDE}"',
    f"echo 'rm -rf {OUTSIDE}' | bash",
    f"bash <<'EOF'\necho it's\nrm -rf {OUTSIDE}\nEOF",
    f"cat > s.sh <<'EOF'\nrm -rf {OUTSIDE}\nEOF\nbash s.sh",
    f"cmd /c rmdir /s /q {OUTSIDE}",
    f"cmd //c rmdir //s //q {OUTSIDE}",
    f"cmd /c rmdir /q /s {OUTSIDE}",
    f"cmd /c rd /s/q {OUTSIDE}",
    f'powershell -Command "Remove-Item -Recurse {OUTSIDE}"',
])
def test_denies_a_recursive_delete_in_any_position(ro_repo: Path, cmd: str) -> None:
    assert _decide(ro_repo, cmd) is DecisionKind.DENY


@pytest.mark.parametrize("cmd", [
    f"Remove-Item {OUTSIDE} -r",
    f"Remove-Item -rec {OUTSIDE}",
    f"Remove-Item -Force -Recurse:$true {OUTSIDE}",
    f"Remove-Item -Path {OUTSIDE} -Recurse",
    f"ri -r -fo {OUTSIDE}",
    f"rm -Recurse -Force {OUTSIDE}",
    f"del -Recurse {OUTSIDE}",
    f"Get-Date\nRemove-Item -Recurse {OUTSIDE}",
    f"Remove-Item `\n  -Recurse {OUTSIDE}",
    f"if (Test-Path x) {{ Remove-Item -Recurse {OUTSIDE} }}",
    f"try {{ Get-Date }} finally {{ Remove-Item {OUTSIDE} -Recurse -Force }}",
    f"$null = Remove-Item -Recurse {OUTSIDE}",
    f"'a','b' | ForEach-Object {{ Remove-Item $_ -Recurse }}",
    f"Remove-Item -Recurse docs,{OUTSIDE}",
])
def test_denies_a_recursive_delete_in_powershell(ro_repo: Path, cmd: str) -> None:
    assert _decide(ro_repo, cmd, "PowerShell") is DecisionKind.DENY


@pytest.mark.parametrize("cmd", [
    f"rm -rf /tmp/x {OUTSIDE}",
    f"rm -rf {OUTSIDE} /tmp/x",
    f"rm -rf /tmp/x; rm -rf {OUTSIDE}",
    f"rm -rf {OUTSIDE} > /tmp/log.txt",
    f"rm -rf {OUTSIDE} 2>/tmp/log.txt",
    f"cp a /tmp/b && rm -rf {OUTSIDE}",
    f"rm -rf {OUTSIDE} # como en /tmp/x",
    "rm -rf /tmp/../srv/datos",
    "rm -rf /tmp/$X/../../srv",
    f"rm -rf {{/tmp/a,{OUTSIDE}}}",
    f"rm -rf $(cat /tmp/lista)",
    f"X=/tmp/a; X={OUTSIDE}; rm -rf $X",
    f"X=/tmp/a; X=$(cat lista); rm -rf $X",
    f"X=/tmp/a; for X in {OUTSIDE}; do rm -rf $X; done",
    f"rm -rf $X; X=/tmp/a",
    "cd ..\nrm -rf docs",
    "{ cd ..; rm -rf docs; }",
])
def test_a_temp_path_does_not_clear_the_other_targets(ro_repo: Path, cmd: str) -> None:
    assert _decide(ro_repo, cmd) is DecisionKind.DENY


def test_a_temp_path_does_not_clear_the_others_in_powershell(ro_repo: Path) -> None:
    for cmd in (f"Remove-Item -Recurse C:\\temp\\a,{OUTSIDE}", f"Remove-Item -Recurse {OUTSIDE} -Exclude C:\\temp\\a"):
        assert _decide(ro_repo, cmd, "PowerShell") is DecisionKind.DENY


@pytest.mark.parametrize("cmd", [
    "rm -f -r build",
    "rm --recursive --force build src/__pycache__",
    "echo hola\nrm -rf build",
    "{ rm -rf build; }",
    "if [ -d build ]; then rm -rf build; fi",
    "for d in build docs; do rm -rf $d; done",
    "rm -rf build 2>/dev/null || true",
    "rm -rf build > salida.txt 2>&1",
    "bash -c 'rm -rf build'",
    "cmd /c rmdir /s /q build",
    "rm -rf /tmp/x /tmp/y",
    "rm -rf /tmp/x/*",
    "rm -rf /tmp/x/{a,b}",
    "rm -rf /tmp/x/$RANDOM",
    "(rm -rf /tmp/x; echo listo)",
    "for d in /tmp/a /tmp/b; do rm -rf \"$d\"; done",
    "X=/tmp/a; Y=$X/sub; rm -rf $Y",
    f"rm -f {OUTSIDE}/a.txt",  # un fichero suelto no es un borrado recursivo
    f"rmdir {OUTSIDE}",
    f"git rm -r docs",
    f"docker run --rm -v a:b img",
    f"echo rm -rf {OUTSIDE}",
    f"echo 'primero\nrm -rf {OUTSIDE}'",
    f"grep -rn 'rm -rf {OUTSIDE}' docs",
    f"gh pr create --title x --body 'uso:\nrm -rf {OUTSIDE}'",
    f"# rm -rf {OUTSIDE}\necho listo",
    f"py -X utf8 - <<'EOF'\ncasos = ['rm -rf {OUTSIDE}']\nEOF",
    f"py -X utf8 -c \"print('x; rm -rf {OUTSIDE}')\"",
])
def test_allows_the_legitimate_neighbours(ro_repo: Path, cmd: str) -> None:
    assert _decide(ro_repo, cmd) is DecisionKind.ALLOW


@pytest.mark.parametrize("cmd", [
    "Remove-Item -Recurse -Force build -ErrorAction SilentlyContinue",
    "Remove-Item build -Recurse -Force -Confirm:$false",
    "if (Test-Path build) { Remove-Item build -r -fo }",
    "Remove-Item -Recurse build,docs",
    "Remove-Item -Recurse -Force C:\\temp\\x -ea 0",
    "Remove-Item C:\\temp\\x -Recurse -Force",
    f"Remove-Item {OUTSIDE}\\a.txt -Force",
    f"rm -Force {OUTSIDE}\\a.txt",
    f"Write-Output 'Remove-Item -Recurse {OUTSIDE}'",
])
def test_allows_the_legitimate_neighbours_in_powershell(ro_repo: Path, cmd: str) -> None:
    assert _decide(ro_repo, cmd, "PowerShell") is DecisionKind.ALLOW
