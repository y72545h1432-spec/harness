"""confirm_guard sigue la orden que borra: la carpeta de un `cd`, lo que crea `mktemp`, lo que encuentra `find` y lo que
llega por una tubería. Pasa lo que git ignora y lo temporal; lo demás, no."""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from harness.governance import guards
from harness.tools.events import DecisionKind, EventType, HarnessEvent
from test_delete_in_repo import OUTSIDE, _decide, _drop_repo, _git, _make_repo

ALLOW, DENY = DecisionKind.ALLOW, DecisionKind.DENY
REGENERABLE = ("target", ".next", "coverage", ".tox", ".mypy_cache", "venv", ".ruff_cache", ".turbo", "out", ".nuxt")


def _fill(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "x.txt").write_text("x", encoding="utf-8")


@pytest.fixture(scope="module")
def repo() -> Path:
    root = _make_repo(f"walk-{time.time_ns()}")
    (root / ".gitignore").write_text("build/\ndist/\nnode_modules/\n" + "".join(f"{n}/\n" for n in REGENERABLE), encoding="utf-8")
    _git(root, "commit", "-qam", "ignore")
    for name in ("frontend/node_modules", "frontend/src", "pkgs/a/node_modules", "pkgs/b/node_modules", "notas/node_modules",
                 "app/dist", *REGENERABLE):
        _fill(root / name)
    (root / "notas" / "x.txt").write_text("x", encoding="utf-8")
    _git(root, "add", "frontend/src")
    _git(root, "commit", "-qm", "front")
    yield root
    _drop_repo(root)


# --- cd ---------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("cmd", [
    "cd frontend && rm -rf node_modules",
    "cd frontend; rm -rf node_modules; npm ci",
    "cd frontend\nrm -rf ./node_modules",
    "cd ./frontend && rm -rf node_modules && cd .. && rm -rf build",
    "cd frontend && cd .. && rm -rf build",
    "cd frontend && cd - && rm -rf build",
    "pushd frontend && rm -rf node_modules && popd && rm -rf build",
    "D=frontend; cd $D && rm -rf node_modules",
    "(cd frontend && rm -rf node_modules); rm -rf build",
    "bash -c 'cd frontend && rm -rf node_modules'",
    "for d in pkgs/a pkgs/b; do (cd $d && rm -rf node_modules); done",
])
def test_el_borrado_sigue_un_cd_literal(repo, cmd):
    assert _decide(repo, cmd) is ALLOW


def test_tras_un_cd_a_la_carpeta_temporal_se_borra_lo_de_dentro(repo, tmp_path):
    assert _decide(repo, f"cd {tmp_path.as_posix()} && rm -rf salida *.log") is ALLOW
    assert _decide(repo, f"cd {tmp_path.as_posix()} && find . -name '*.log' -delete") is ALLOW


def test_el_borrado_sigue_un_cd_literal_en_powershell(repo):
    for cmd in ("Set-Location frontend; Remove-Item -Recurse -Force node_modules",
                f'cd "{repo / "frontend"}"; Remove-Item node_modules -Recurse -Force'):
        assert _decide(repo, cmd, "PowerShell") is ALLOW, cmd


@pytest.mark.parametrize("cmd", [
    "cd notas && rm -rf .",
    "cd frontend && rm -rf ../notas",
    "cd frontend && rm -rf docs",  # `docs` está arriba, no ahí
    "cd $X && rm -rf node_modules",
    "cd $(cat donde) && rm -rf node_modules",
    "cd frontend && cd ~ && rm -rf docs",
    "cd no-existe; rm -rf notas",
    "cd /tmp/no-existe-jamas; rm -rf notas",  # si el `cd` falla, borra la de aquí
    "cd /tmp && rm -rf ../srv",
    "(cd /tmp/x); rm -rf notas",
    "cd frontend && rm -rf src notas",
    "echo \"`rm -rf notas`\"",
    "if [ -n \"$X\" ]; then cd build; fi; rm -rf ../notas",
    "if [ -n \"$X\" ]; then cd /tmp; fi; rm -rf notas",
])
def test_el_cd_no_abre_lo_que_no_es_recuperable(repo, cmd):
    assert _decide(repo, cmd) is DENY


@pytest.mark.parametrize("cmd", [
    "cd /tmp && rm -rf \"$X\"", "cd /tmp && rm -rf $X/notas", "cd /tmp; rm -rf $(cat donde)", "cd /tmp && rm -rf `cat donde`",
    "cd /tmp && rm -rf \"${X}\"", "rm -rf /tmp/$X", "rm -rf \"/tmp/a/$X\"", "rm -rf /tmp/$(cat donde)", "rm -rf $X/tmp/a",
    "X=../../srv; rm -rf /tmp/$X", "find /tmp/$X -delete", "find \"/tmp/a/$X\" -exec rm -rf {} +",
    "cat lista | xargs -I{} rm -rf \"/tmp/{}\"", "cat lista | xargs -I% rm -rf /tmp/%", "cat lista | xargs -I X rm -rf /tmp/X",
    "cat lista | xargs -I X rm -rf build/X", "for d in $(ls); do rm -rf \"/tmp/$d\"; done", "rm -rf build/$X",
    "find . -name node_modules -exec rm -rf \"/tmp/{}\" \\;",
])
def test_una_parte_sin_resolver_no_se_aprueba_por_estar_dentro_de_otra_ruta(repo, cmd):
    """`$X` puede valer `../..`, una ruta absoluta o nada."""
    assert _decide(repo, cmd) is DENY


@pytest.mark.parametrize("cmd", [
    "Set-Location C:\\temp; Remove-Item -Recurse $x", "Remove-Item -Recurse \"C:\\temp\\$x\"",
    "Get-ChildItem \"C:\\temp\\$x\" -Recurse | Remove-Item -Recurse", "cmd /c rd /s /q C:\\temp\\%X%",
    "Remove-Item -Recurse \"C:\\temp\\$($o.Name)\"", "Set-Location C:\\temp; Remove-Item -Recurse (Get-Content lista.txt)",
])
def test_una_parte_sin_resolver_tampoco_en_powershell(repo, cmd):
    assert _decide(repo, cmd, "PowerShell") is DENY


@pytest.mark.parametrize("cmd", [
    "rm -rf /tmp/build-$$", "rm -rf /tmp/run-$RANDOM/x", "for d in a b; do rm -rf \"/tmp/x/$d\"; done", "cd /tmp && rm -rf x*/[ab]?",
])
def test_lo_que_se_sabe_resolver_sigue_pasando(repo, cmd):
    assert _decide(repo, cmd) is ALLOW


@pytest.mark.parametrize("cmd", [
    "mkdir -p /tmp/nueva-1/a && cd /tmp/nueva-1/a && rm -rf sub",
    "mkdir -p frontend && cd frontend && rm -rf node_modules && cd .. && rm -rf build",
    "cd /tmp/no-existe-jamas && rm -rf sub",  # si el `cd` falla, el borrado no corre
])
def test_entrar_con_y_en_una_carpeta_recien_creada(repo, cmd):
    assert _decide(repo, cmd) is ALLOW


@pytest.mark.parametrize("cmd", [
    "mkdir nueva && cd nueva && rm -rf build",  # tras un `cd`, que `build` no exista no dice nada
    "mkdir -p /tmp/nueva-1 && cd /tmp/nueva-1; rm -rf notas", "mkdir /tmp/nueva-1 && cd /tmp/nueva-1\nrm -rf notas",
    "cd /tmp/no-existe-jamas && ls || rm -rf notas",
])
def test_tras_la_cadena_el_cd_pudo_fallar(repo, cmd):
    assert _decide(repo, cmd) is DENY


def test_el_tmp_de_git_bash_es_la_carpeta_temporal(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(guards.tempfile, "gettempdir", lambda: str(tmp_path))
    (tmp_path / "trabajo").mkdir()
    assert _decide(repo, "cd /tmp/trabajo; rm -rf notas") is ALLOW
    assert _decide(repo, "cd /tmp/trabajo-no; rm -rf notas") is DENY


# --- Variables con más de un valor posible ----------------------------------------------------------------------------

@pytest.mark.parametrize("cmd", [
    "D=notas; [ -n \"$X\" ] && D=/tmp/a; rm -rf $D",
    "D=notas\nif [ -n \"$X\" ]; then\n  D=/tmp/a\nfi\nrm -rf $D",
    "D=notas; if [ -n \"$X\" ]; then D=/tmp/a; fi; rm -rf $D",
    "D=/tmp/a; if [ -n \"$X\" ]; then D=notas; fi; rm -rf $D",
    "[ -n \"$X\" ] && D=/tmp/a; rm -rf $D/b",  # sin el primer valor, `/b`
    "[ -n \"$D\" ] || D=/tmp/a; rm -rf \"$D\"",
    "if [ -n \"$X\" ]; then D=/tmp/a; fi; rm -rf $D/b",
    "case $X in a) D=/tmp/a;; esac; rm -rf $D/b",
    "(D=/tmp/a); rm -rf $D/b",
    "bash -c 'D=/tmp/a'; rm -rf $D/b",
    "f() { D=/tmp/a; }; rm -rf $D/b",
    "D=/tmp/a; trap 'rm -rf $D' EXIT; D=notas; rm -rf $D",
    "cd src && D=/tmp/a; rm -rf $D/*", "cd src && D=/tmp/a; rm -rf $D/usr", "cd src && D=/tmp/a; rm -rf $D/trabajo-9/../usr",
    "cd src && D=/tmp/a; find $D -delete", "cd src && D=/tmp/a; cd $D; rm -rf notas", "cd src && D=/tmp/a; rm -rf ${D}notas",
    "grep -q x a.txt && D=/tmp/a; rm -rf $D/trabajo-9",
])
def test_una_variable_con_dos_valores_posibles_no_se_aprueba_por_uno(repo, cmd):
    assert _decide(repo, cmd) is DENY


def test_una_ruta_de_red_no_se_busca(repo, monkeypatch):
    """Preguntar por un equipo que no está tarda segundos."""
    asked = []
    real = os.path.isdir
    monkeypatch.setattr(guards.os.path, "isdir", lambda p: asked.append(str(p)) or real(p))
    monkeypatch.setattr(guards, "_delete_resolve", lambda t, base: asked.append(t))
    for tool, cmd in (("Bash", r"rm -rf '\\equipo-no\compartida\x'"), ("Bash", "cd src && S=/tmp/a; R=\"$S\\\\real\"; rm -rf $R/x"),
                      ("PowerShell", r"cd \\equipo-no\compartida; Remove-Item -Recurse x")):
        assert _decide(repo, cmd, tool) is DENY, cmd
    assert not [a for a in asked if a.startswith(("\\\\", "//"))]


def test_una_variable_con_dos_valores_posibles_en_powershell(repo):
    for cmd in ("$d = 'notas'; if ($x) { $d = 'C:\\temp\\a' }; Remove-Item -Recurse $d",
                "$d = 'C:\\temp\\a'; if ($x) { $d = 'notas' }; Remove-Item -Recurse $d",
                "if ($x) { $d = 'C:\\temp\\a' }; Remove-Item -Recurse \"$d\\b\""):
        assert _decide(repo, cmd, "PowerShell") is DENY, cmd
    assert _decide(repo, "if ($x) { $d = 'C:\\temp\\a'; Remove-Item -Recurse $d }", "PowerShell") is ALLOW


@pytest.mark.parametrize("cmd", [
    "mkdir -p x && D=/tmp/a && rm -rf $D/b", "if [ -d x ]; then D=/tmp/a; rm -rf $D/b; fi",
    "D=/tmp/a; [ -n \"$X\" ] && D=/tmp/b; rm -rf $D/c",  # los dos valen
    "[ -n \"$X\" ] && D=notas; D2=/tmp/a && rm -rf $D2/c", "(D=/tmp/a; rm -rf $D/b)",
    # Si el `cd` falla, `$D` está vacía, y en `/trabajo-9` no hay nada que borrar.
    "cd src && D=/tmp/a; rm -rf \"$D\"; rm -rf $D/trabajo-9", "cd src && D=/tmp/a && mkdir -p $D\nE=$D/trabajo-9; rm -rf $E",
])
def test_una_variable_con_un_valor_seguro_pasa(repo, cmd):
    assert _decide(repo, cmd) is ALLOW


# --- Lo regenerable que git ignora ------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", REGENERABLE)
def test_lo_regenerable_e_ignorado_se_borra(repo, name):
    assert _decide(repo, f"rm -rf {name}") is ALLOW
    assert _decide(repo, f"Remove-Item -Recurse -Force {name}", "PowerShell") is ALLOW


def test_un_nombre_corriente_sin_ignorar_no_es_regenerable():
    """`out` o `target` pueden ser de la persona: solo cuentan si git los ignora."""
    root = _make_repo(f"plain-{time.time_ns()}")
    try:
        (root / ".gitignore").write_text("", encoding="utf-8")
        for name in ("out", "target", "venv"):
            _fill(root / name)
            assert _decide(root, f"rm -rf {name}") is DENY, name
            assert _decide(root, f"find . -name {name} -exec rm -rf {{}} +") is DENY, name
        for name in ("dist", "build"):  # también se escriben a mano
            _fill(root / name)
            assert _decide(root, f"rm -rf {name}") is DENY, name
        for name in ("node_modules", "__pycache__", ".venv", ".pytest_cache"):  # nadie guarda nada suyo ahí
            _fill(root / name)
            assert _decide(root, f"rm -rf {name}") is ALLOW, name
    finally:
        _drop_repo(root)


def test_una_carpeta_regenerable_que_no_existe_se_puede_borrar(repo, tmp_path):
    """No hay nada que perder, si se sabe dónde se busca: los límites, en `test_delete_shortcuts.py`."""
    for cmd in ("rm -rf .parcel-cache", "rm -rf src/dist src/node_modules"):
        assert _decide(repo, cmd) is ALLOW, cmd
    for cmd in ("cd src && rm -rf ../.gradle", f"rm -rf {OUTSIDE}/dist", "rm -rf no-existe", "mv notas .gradle && rm -rf .gradle", "rm -rf no-existe/$X", "cd $X && rm -rf dist", "rm -rf node_modules notas", "rm -rf .parcel-cache/.."):
        assert _decide(repo, cmd) is DENY, cmd


def test_un_fichero_seguido_dentro_de_una_carpeta_ignorada_cuenta():
    root = _make_repo(f"tracked-{time.time_ns()}")
    try:
        (root / ".gitignore").write_text("target/\nnode_modules/\n", encoding="utf-8")
        for name in ("target", "node_modules"):
            _fill(root / name)
            (root / name / "deep").mkdir()
            (root / name / "deep" / "keep.txt").write_text("v1", encoding="utf-8")
            _git(root, "add", "-f", f"{name}/deep/keep.txt")
        _git(root, "add", ".gitignore")
        _git(root, "commit", "-qm", "keep")
        for name in ("target", "node_modules"):
            assert _decide(root, f"rm -rf {name}") is ALLOW, name  # sin cambios: git lo devuelve
            (root / name / "deep" / "keep.txt").write_text("v2", encoding="utf-8")
            assert _decide(root, f"rm -rf {name}") is DENY, name
            assert _decide(root, f"find . -name {name} -exec rm -rf {{}} +") is DENY, name
    finally:
        _drop_repo(root)


def test_git_no_lista_uno_a_uno_lo_ignorado(repo, monkeypatch):
    """Con un `node_modules` enorme, `--untracked-files=all` imprime cada fichero y se pasa del plazo."""
    printed: list[str] = []
    real = subprocess.run

    def spy(args, **kw):
        done = real(args, **kw)
        printed.append(done.stdout or "")
        return done

    for n in range(50):
        (repo / "frontend" / "node_modules" / f"{n}.js").write_text("", encoding="utf-8")
    monkeypatch.setattr(subprocess, "run", spy)
    assert _decide(repo, "rm -rf frontend/node_modules") is ALLOW
    assert printed and max(len(p.splitlines()) for p in printed) <= 2


# --- mktemp y la carpeta temporal -------------------------------------------------------------------------------------

@pytest.mark.parametrize("cmd", [
    "D=$(mktemp -d); echo a > $D/x; rm -rf \"$D\"",
    "D=$(mktemp -d) && cd \"$D\" && git init -q sub && rm -rf sub && cd - && rm -rf \"$D\"",
    "D=$(mktemp -d) || exit 1\ncd \"$D\" && git init -q sub && rm -rf sub\ncd - && rm -rf \"$D\"",
    "D=$(mktemp -d) || { echo no >&2; exit 1; }\nrm -rf $D/*",
    "D=$(mktemp -d) && cp a $D/ || exit 1\nrm -rf $D/a",
    "cd src && D=$(mktemp -d) && cp a $D; rm -rf \"$D\"",  # si falló, `$D` está vacía
    "D=`mktemp -d`; rm -rf $D",
    "D=\"$(mktemp -d -t demo.XXXX)\" && rm -rf \"$D\"/*",
    "D=$(mktemp -d ./tmp.XXXX); rm -rf ${D}",
    "export D=$(mktemp -d); trap 'rm -rf \"$D\"' EXIT",
    "D=$(mktemp --directory) && rm -rf $D/a $D/b",
    "D=$(mktemp --directory); rm -rf $D",
    "D=$(mktemp -d); D=$(mktemp -d); rm -rf $D",
])
def test_lo_que_crea_mktemp_se_borra(repo, cmd):
    assert _decide(repo, cmd) is ALLOW


@pytest.mark.parametrize("cmd", [
    f"D=$(mktemp -d); D={OUTSIDE}; rm -rf $D",
    "D=$(mktemp -d); D=$(cat donde); rm -rf $D",
    "D=$(mktemp -d); read D; rm -rf $D",
    "D=$(mktemp -d); for D in notas; do rm -rf $D; done",
    f"D={OUTSIDE}; [ -n \"$T\" ] && D=$(mktemp -d); rm -rf $D",
    "D=$(mktemp -d); rm -rf $D/..",
    f"D=$(mktemp -d); rm -rf $D {OUTSIDE}",
    "D=$(mktemp -d && cat donde); rm -rf $D",
    "D=$(mktemp); rm -rf $E",
    # Si `mktemp` falla, `$D` está vacía: `rm -rf /*`, o se borra en la carpeta de antes.
    "D=$(mktemp -d); rm -rf $D/*", "D=$(mktemp -d); rm -rf $D/", "D=$(mktemp -d); rm -rf \"$D/a\"",
    "D=$(mktemp -d); cd \"$D\"; rm -rf notas", "D=$(mktemp -d); cd \"$D\" && rm -rf notas", "cd $(mktemp -d); rm -rf notas",
    "cd $(mktemp -d); rm -rf build", "D=$(mktemp -d); find $D -delete", "D=$(mktemp -d) && cd $D\nrm -rf notas",
    "D=$(mktemp -d) && ls; rm -rf $D/*", "D=$(mktemp -d) || echo no; rm -rf $D/*", "D=$(mktemp -d) || { echo no; }; rm -rf $D/*",
])
def test_una_variable_reasignada_no_es_la_de_mktemp(repo, cmd):
    assert _decide(repo, cmd) is DENY


def test_la_carpeta_temporal_de_mac_y_linux_es_temporal(repo, monkeypatch):
    for cmd in ("rm -rf /var/folders/ab/c1d2/T/x", "rm -rf /private/var/folders/ab/c1d2/T/x/y",
                "find /var/folders/ab/c1d2/T/x -name '*.o' -delete"):
        assert _decide(repo, cmd) is ALLOW, cmd
    for cmd in ("rm -rf /var/folders/ab", "rm -rf /var/folders/ab/c1d2/C/x", "rm -rf /var/folders/ab/c1d2/T/../C"):
        assert _decide(repo, cmd) is DENY, cmd
    monkeypatch.setenv("TMPDIR", "/srv/sesion/zona")
    for cmd in ("rm -rf $TMPDIR/x", 'rm -rf "${TMPDIR}/x"', "rm -rf /srv/sesion/zona/x", "find $TMPDIR/x -delete"):
        assert _decide(repo, cmd) is ALLOW, cmd
    assert _decide(repo, "rm -rf /srv/sesion/otra") is DENY
    assert guards._is_temp_path("/srv/sesion/zona/x")


@pytest.mark.parametrize("value", ["/", "/srv", str(Path.home()), str(Path.home().parent)])
def test_un_tmpdir_demasiado_ancho_no_abre_nada(repo, monkeypatch, value):
    monkeypatch.setenv("TMPDIR", value)
    assert _decide(repo, "rm -rf ~/notas") is DENY
    assert _decide(repo, "rm -rf /srv/datos") is DENY


# --- find y xargs -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("cmd", [
    "find /tmp/x -type f -delete",
    "find /tmp/x /tmp/y -name '*.log' -mtime +3 -delete",
    "find /tmp/x -mindepth 1 -exec rm -rf {} +",
    "find build -type f -delete",
    "find . -type d -name node_modules -prune -exec rm -rf {} +",
    "find . -name node_modules -type d -exec rm -rf '{}' \\;",
    "find pkgs \\( -name node_modules -o -name build \\) -exec rm -rf {} +",
    "find . -name .git -prune -o -name node_modules -exec rm -rf {} +",
    "find . -name __pycache__ -type d -print0 | xargs -0 rm -rf",
    "find . -name __pycache__ | grep -v frontend | xargs -r -n 10 rm -rf",
    "find . -type d -name dist | xargs rm -rf",
    "find /tmp/x -type d | xargs -I{} rm -rf {}",
    "echo build frontend/node_modules | xargs rm -rf",
    "printf '%s\\n' /tmp/a /tmp/b | xargs rm -rf",
    "xargs rm -f < lista.txt",  # ficheros sueltos: no es un borrado recursivo
    "find . -name '*.orig' -exec rm {} +",
    "find . -name '*.orig' | xargs rm -f",
    "find . -name '*.py' -exec grep -l x {} +",
    "find . -type d -empty -delete",
    "find src -type f | xargs wc -l",
])
def test_find_y_xargs_borran_lo_temporal_y_lo_regenerable(repo, cmd):
    assert _decide(repo, cmd) is ALLOW


@pytest.mark.parametrize("cmd", [
    "find . -delete",
    "find -name '*.txt' -delete",
    "find /tmp/x notas -delete",
    "find -L /tmp/x -delete",
    "find . -type d -exec rm -rf {} +",
    "find . -name 'not*' -exec rm -rf {} \\;",
    "find notas -exec rm -r {} +",
    "find . -name notas -prune -exec rm -rf {} +",
    "find . -not -name node_modules -exec rm -rf {} +",
    "find . ! -name node_modules -exec rm -rf {} +",
    "find . -name node_modules -o -type d -exec rm -rf {} +",
    "find . -name node_modules -exec rm -rf {} notas +",
    "find . -exec sudo rm -rf {} +",
    "find . -type d -execdir rm -rf {} +",
    f"find {OUTSIDE} -name node_modules -exec rm -rf {{}} +",  # sin git no se sabe si se regenera
    "find . -name node_modules -exec rm -rf {}/.. \\;",
    "find . -type d | xargs rm -rf",
    "find . -name node_modules | xargs rm -rf notas",
    "find . -name node_modules | xargs dirname | xargs rm -rf",
    "cat lista.txt | xargs rm -rf",
    "ls | xargs rm -rf",
    "xargs rm -rf < lista.txt",
    "echo notas | xargs rm -rf",
    "echo build notas | xargs -n1 sudo rm -rf",
    "find /tmp/x | xargs -I{} rm -rf {}/../..",
])
def test_find_y_xargs_no_borran_lo_demas(repo, cmd):
    assert _decide(repo, cmd) is DENY


# Los ficheros sueltos que casan con un patrón: da igual cómo se escriba.
def _four_ways(pattern: str) -> list[tuple[str, str]]:
    return [("Bash", f"find . -name '{pattern}' -delete"), ("Bash", f"find . -type f -name '{pattern}' -exec rm {{}} +"),
            ("Bash", f"find . -name '{pattern}' -exec rm -rf {{}} \\;"), ("Bash", f"find . -name '{pattern}' -print0 | xargs -0 rm -f"),
            ("PowerShell", f"Get-ChildItem -Recurse -Filter {pattern} | Remove-Item"),
            ("PowerShell", f"gci . -r -Include {pattern} | % {{ Remove-Item $_.FullName }}")]


@pytest.mark.parametrize("pattern", ["*.pyc", "*.log", "*.o", "*.class", ".DS_Store", "*.tmp", "*.swp", "*~"])
def test_lo_que_genera_un_programa_se_borra_por_patron(repo, pattern):
    for tool, cmd in _four_ways(pattern):
        assert _decide(repo, cmd, tool) is ALLOW, cmd


def test_un_patron_que_solo_da_con_lo_que_git_devuelve_pasa(repo):
    for tool, cmd in _four_ways("*.py"):  # `src/a.py`, seguido y sin cambios
        assert _decide(repo, cmd, tool) is ALLOW, cmd
    (repo / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
    try:
        for tool, cmd in _four_ways("*.py"):
            assert _decide(repo, cmd, tool) is DENY, cmd
    finally:
        _git(repo, "checkout", "-q", "--", "src/a.py")


@pytest.mark.parametrize("pattern", ["*.txt", "*", "x.*", "HEAD", "*.local"])
def test_un_patron_que_da_con_algo_que_git_no_devuelve_se_niega(repo, pattern):
    """`x.txt` está sin seguir; `HEAD` y `*`, también dentro de `.git`; y lo ignorado tampoco vuelve."""
    with (repo / ".gitignore").open("a", encoding="utf-8") as fh:
        fh.write("*.local\n")
    (repo / "conf.local").write_text("x", encoding="utf-8")
    try:
        for tool, cmd in _four_ways(pattern):
            assert _decide(repo, cmd, tool) is DENY, cmd
    finally:
        (repo / "conf.local").unlink()
        _git(repo, "checkout", "-q", "--", ".gitignore")


@pytest.mark.parametrize("cmd", [
    f"find {OUTSIDE} -name '*.md' -exec rm {{}} +", f"find {OUTSIDE} -type f | xargs rm", "find . -type f -exec rm {} +",
    "find . -name '*.log' -o -name '*.txt' -exec rm {} +", "find . ! -name '*.log' -exec rm {} +", "find . -path '*.log' -delete",
])
def test_los_ficheros_sueltos_de_un_find_sin_un_patron_seguro_se_niegan(repo, cmd):
    assert _decide(repo, cmd) is DENY


@pytest.mark.parametrize("cmd", [
    "Get-ChildItem build -Recurse | Remove-Item -Force",
    "Get-ChildItem C:\\temp\\x -Recurse | Remove-Item -Recurse -Force",
    "gci -Recurse -Directory -Filter node_modules | Remove-Item -Recurse -Force",
    "Get-ChildItem -Path . -Include __pycache__,node_modules -Recurse -Directory | ForEach-Object { Remove-Item $_.FullName -Recurse }",
    "gci -r -Directory | Where-Object { $_.Name -eq 'node_modules' } | ri -r -fo",
    "Get-ChildItem C:\\temp\\x -Recurse -File | % { ri $_ }",
    "Get-ChildItem notas | Remove-Item",  # sin recorrer carpetas
    "Get-ChildItem . -Recurse | Select-Object Name",
    "Get-Item build | Remove-Item -Recurse -Force",
])
def test_una_tuberia_de_powershell_borra_lo_temporal_y_lo_regenerable(repo, cmd):
    assert _decide(repo, cmd, "PowerShell") is ALLOW


@pytest.mark.parametrize("cmd", [
    "Get-ChildItem -Recurse | Remove-Item",
    "Get-ChildItem notas -Recurse | Remove-Item -Force",
    "gci notas -r | ri",
    "ls -Recurse -Filter *.txt | Remove-Item",
    "Get-ChildItem notas -Recurse | ForEach-Object { Remove-Item $_ }",
    "Get-ChildItem . -Recurse | Where-Object { $_.Length -gt 1 } | Remove-Item",
    "gci -Recurse -Directory | Where-Object { $_.Name -ne 'node_modules' } | ri -r",
    "Get-ChildItem . | Remove-Item -Recurse -Force",
    "Get-Content lista.txt | Remove-Item -Recurse",
    "gci build,notas -Recurse | Remove-Item",
    "gci 'build','notas' -Recurse | Remove-Item",
    "gci -Recurse -Include 'node_modules','notas' | Remove-Item -Recurse",
    "gci build -Recurse | ForEach-Object { 'notas' } | Select-Object FullName | Remove-Item -Recurse",
])
def test_una_tuberia_de_powershell_no_borra_lo_demas(repo, cmd):
    assert _decide(repo, cmd, "PowerShell") is DENY


# --- Un solo plazo para git -------------------------------------------------------------------------------------------

def test_los_procesos_de_git_comparten_un_plazo(repo, monkeypatch):
    from harness import _hook_entry

    assert guards.PUSH_SCAN_S + guards.DELETE_CHECK_S < _hook_entry.BUDGET_S
    assert guards.DELETE_CHECK_S <= _hook_entry.BUDGET_S / 4
    seen: list[float] = []

    def slow(args, *, timeout, **kw):
        seen.append(timeout)
        time.sleep(min(timeout, 0.2))
        raise subprocess.TimeoutExpired(args, timeout)

    monkeypatch.setattr(subprocess, "run", slow)
    monkeypatch.setattr(guards, "DELETE_CHECK_S", 0.3)
    guard = guards.make_confirm_guard(state_root=repo / ".state-unused")
    start = time.monotonic()
    dec = guard(HarnessEvent(EventType.PRE_TOOL, "claude-code", cwd=str(repo), tool_name="Bash",
                             tool_input={"command": "rm -rf " + " ".join(REGENERABLE)}))
    assert dec.decision is DENY and "git" in dec.reason and "smaller" in dec.reason
    assert time.monotonic() - start < 2 and max(seen) <= 0.3


# --- git clean en seco ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("cmd", [
    "git clean -n", "git clean -fdxn", "git clean -nfdx", "git clean -fd --dry-run", "git clean -fdx -n -- build",
    "git clean -ndx -e node_modules | head", "git -C frontend clean -f -d -n",
])
def test_el_ensayo_de_git_clean_pasa(repo, cmd):
    assert _decide(repo, cmd) is ALLOW


@pytest.mark.parametrize("cmd", [
    "git clean -fd", "git clean -fdx -- -n", "git clean -fde -n", "git clean -fd -e -n", "git clean -fd --exclude -n",
    "git clean -fd --dry-run --no-dry-run", "git clean -n; git clean -fd", "git clean -n && git clean -fdx",
    "git clean -fd # -n", "echo $(git clean -fd) -n", "git clean -fd > -n", "git clean -n $(git clean -fd)",
    "git clean -fd\n-n",
])
def test_lo_que_no_es_un_ensayo_se_niega(repo, cmd):
    assert _decide(repo, cmd) is DENY


@pytest.mark.parametrize("cmd", ["git stash drop", "git push --force-with-lease"])
def test_lo_que_se_queda_como_estaba(repo, cmd):
    assert _decide(repo, cmd) is DENY
