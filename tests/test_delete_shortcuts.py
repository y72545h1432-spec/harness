"""confirm_guard aprueba un borrado sin preguntar a git en muy pocos casos, y cada uno tiene aquí su límite: la carpeta que no
existe, el fichero que una herramienta vuelve a hacer, y lo que corre en otra máquina, que no se aprueba nunca."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from harness.governance import guards
from harness.tools.events import DecisionKind
from test_delete_in_repo import OUTSIDE, _decide, _drop_repo, _git, _make_repo

ALLOW, DENY = DecisionKind.ALLOW, DecisionKind.DENY
on_windows = pytest.mark.skipif(os.name != "nt", reason="PowerShell drives")


def _write(root: Path, *names: str) -> None:
    for name in names:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("x", encoding="utf-8")


@pytest.fixture(scope="module")
def repo() -> Path:
    """`sub` es otro repo y `wt` un worktree; `notas`, `sub/build` y `wt/out` están hechas a mano."""
    root = _make_repo(f"shortcuts-{time.time_ns()}")
    (root / ".gitignore").write_text("build/\n*.log\n", encoding="utf-8")
    _git(root, "commit", "-qam", "ignore")
    sub = root / "sub"
    sub.mkdir()
    _git(sub, "init", "-q")
    _git(sub, "config", "user.email", "t@t")
    _git(sub, "config", "user.name", "t")
    _write(sub, "a.py")
    _git(sub, "add", "a.py")
    _git(sub, "commit", "-qm", "init")
    _git(root, "worktree", "add", "-q", "-b", "other", str(root / "wt"))
    _write(root, "notas/x.txt", "src/a.py.orig", "src/c.tmp", "debug.log", "src/d.pyc", "sub/build/mano.txt", "wt/src/new.py", "wt/out/x.txt")
    yield root
    _drop_repo(root)


# --- la carpeta que no existe ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("cmd", ["rm -rf dist", "rm -rf ./dist", "rm -rf src/dist", "rm -rf dist .venv", "Remove-Item -Recurse dist",
                                 "Remove-Item -Recurse -Force src\\dist", "mkdir -p docs; rm -rf dist"])
def test_un_nombre_relativo_y_literal_que_no_existe_pasa(repo, cmd):
    assert _decide(repo, cmd, "PowerShell" if cmd.startswith("Remove") else "Bash") is ALLOW


@pytest.mark.parametrize("cmd", [
    "cd src; rm -rf dist", "cd src && rm -rf dist", "cd src && cd .. && rm -rf dist", "pushd src; popd; rm -rf dist",  # hubo un `cd`
    "(cd src); rm -rf dist", "source env.sh; rm -rf dist", "bash -c 'rm -rf dist'", "sh <<'EOF'\nrm -rf dist\nEOF",
    "sudo rm -rf dist", "sudo -u ana rm -rf dist", "su ana -c 'rm -rf dist'", "ssh host rm -rf dist", "wsl rm -rf dist",
    f"rm -rf {OUTSIDE}/dist", "rm -rf ~/dist-9/dist", "rm -rf ../dist-9/dist", "rm -rf src/../dist",  # no es un nombre relativo
    "rm -rf $D/dist", "D=src; rm -rf $D/dist", "rm -rf d*st", "rm -rf {dist,notas}",  # no es literal
    "rm -rf no-existe/dist", "rm -rf no-existe",  # sin la carpeta de encima, o con un nombre cualquiera
    "mv notas dist; rm -rf dist", "ln -s ~/notas dist; rm -rf dist",
])
def test_en_cualquier_otro_caso_que_no_exista_no_dice_nada(repo, cmd):
    assert _decide(repo, cmd) is DENY


@pytest.mark.parametrize("cmd", [
    "Set-Location HKCU:\\temp; Remove-Item -Recurse dist", "Set-Location src; Remove-Item -Recurse dist",
    "Remove-Item -Recurse HKCU:\\Software\\dist", "Remove-Item -Recurse HKCU:\\temp\\x", "ri -r Registry::HKEY_CURRENT_USER\\temp\\x",
    "Remove-Item -Recurse datos:\\dist", "Remove-Item -Recurse datos:\\temp\\x", "Remove-Item -Recurse Env:\\temp\\x",
    "Remove-Item -Recurse Microsoft.PowerShell.Core\\FileSystem::C:\\trabajo",
])
def test_una_ruta_con_proveedor_no_es_del_disco(repo, cmd):
    assert _decide(repo, cmd, "PowerShell") is DENY


@on_windows
def test_con_la_variable_vacia_powershell_borra_en_la_raiz_de_la_unidad(repo, monkeypatch):
    """Git Bash monta su propia raíz; PowerShell usa la del disco, que sí tiene cosas."""
    there = f"{repo.drive}/" + repo.relative_to(repo.anchor).parts[0]
    real = os.path.lexists
    monkeypatch.setattr(guards.os.path, "lexists", lambda p: True if str(p).replace("\\", "/") == f"{repo.drive}/trabajo-9" else real(p))
    cmd = "if ($x) { $d = 'C:\\temp\\a' }; Remove-Item -Recurse \"$d/%s\""
    assert _decide(repo, cmd % Path(there).name, "PowerShell") is DENY
    assert _decide(repo, cmd % "trabajo-9", "PowerShell") is DENY


# --- lo que corre en otra máquina ------------------------------------------------------------------------------------

@pytest.mark.parametrize("where", ["ssh host", "ssh -p 22 ana@host", "docker exec web", "docker exec -it web sh -c", "docker run --rm img",
                                   "docker compose exec web", "podman exec web", "kubectl exec pod --", "wsl", "wsl -d Ubuntu --",
                                   "wsl bash -c"])
@pytest.mark.parametrize("what", ["rm -rf /tmp/x", "rm -rf build", "find /tmp/x -delete", "cd /tmp && rm -rf x"])
def test_un_borrado_en_otra_maquina_se_niega_siempre(repo, where, what):
    """Ni la carpeta temporal ni el `build` de aquí dicen nada de los de allí."""
    for cmd in (f"{where} '{what}'", f'{where} "{what}"', *([f"{where} {what}"] if "&&" not in what else [])):
        assert _decide(repo, cmd) is DENY, cmd


@pytest.mark.parametrize("cmd", ["ssh host <<'EOF'\nrm -rf /tmp/x\nEOF", "ssh host bash -s <<EOF\ncd /tmp\nrm -rf x\nEOF",
                                 "echo 'rm -rf /tmp/x' | ssh host bash", "echo x | xargs ssh host rm -rf"])
def test_tampoco_lo_que_le_llega_por_la_entrada(repo, cmd):
    assert _decide(repo, cmd) is DENY


@pytest.mark.parametrize("cmd", ["ssh host ls; rm -rf build", "ssh host 'df -h'", "docker ps && rm -rf /tmp/x", "docker run --rm -v a:b img make",
                                 "docker rm -f web", "wsl ls /tmp", "ssh host rm /tmp/a.txt"])
def test_lo_que_no_borra_alli_y_lo_que_borra_aqui_sigue_igual(repo, cmd):
    assert _decide(repo, cmd) is ALLOW


# --- los ficheros por patrón -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("pattern", ["*.log", "*.orig", "*.tmp"])
def test_lo_que_nadie_vuelve_a_escribir_no_se_borra_por_patron(repo, pattern):
    """`debug.log` lo ignora git, y los otros dos están sin seguir: ninguno vuelve."""
    for tool, cmd in (("Bash", f"find . -name '{pattern}' -delete"), ("Bash", f"find . -name '{pattern}' | xargs rm -f"),
                      ("PowerShell", f"gci -Recurse -Filter {pattern} | Remove-Item")):
        assert _decide(repo, cmd, tool) is DENY, cmd


def test_lo_que_una_herramienta_vuelve_a_crear_si(repo):
    assert _decide(repo, "find . -name '*.pyc' -delete") is ALLOW
    assert _decide(repo, f"find {OUTSIDE} -name '*.pyc' -delete") is DENY  # fuera de un repo no se sabe


def test_una_carpeta_que_se_llama_como_el_patron_se_mira_por_dentro():
    root = _make_repo(f"folder-{time.time_ns()}")
    try:
        _write(root, "viejo.pyc/notas.txt")
        assert _decide(root, "find . -name '*.pyc' -exec rm -rf {} +") is DENY
        assert _decide(root, "find . -name '*.pyc' -exec rm -f {} +") is ALLOW  # `rm -f` no borra carpetas
    finally:
        _drop_repo(root)


# --- los repos de dentro ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("cmd", ["find . -name build -exec rm -rf {} +", "find . -name out -prune -exec rm -rf {} +", "find . -name '*.py' -delete",
                                 "rm -rf sub", "rm -rf wt", "find . -name sub | xargs rm -rf"])
def test_cada_repo_de_dentro_responde_por_lo_suyo(repo, cmd):
    assert _decide(repo, cmd) is DENY


def test_lo_que_el_repo_de_dentro_tambien_recupera_pasa(repo):
    assert _decide(repo, "find . -name a.py -delete") is ALLOW  # seguido y sin cambios en los tres
    assert _decide(repo, "find . -name node_modules -exec rm -rf {} +") is ALLOW


# --- `env` delante ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("cmd", [
    "env -C . rm -rf notas", "env -iC . rm -rf notas", "env -i -C . rm -rf notas", "env -u X -C . rm -rf notas", "env -C. rm -rf notas",
    "env --chdir=. rm -rf notas", "env --chdir . rm -rf notas", "env -C . -- rm -rf notas", "env -C . A=1 rm -rf notas",
    "env -C src rm -rf ../notas", "env -C notas rm -rf .", "env --chdir notas rm -rf ../notas", "sudo env -C . rm -rf notas",
    "env -C sub rm -rf build",  # el `build` de `sub` está hecho a mano; el de aquí lo ignora git
    "env -C $X rm -rf build", "env -C no-existe rm -rf notas",
])
def test_env_con_otra_carpeta_delante_de_un_borrado_es_el_borrado(repo, cmd):
    assert _decide(repo, cmd) is DENY


@pytest.mark.parametrize("cmd", ["env -C . rm -rf build", "env -C src rm -rf __pycache__", "env --chdir=src rm -rf __pycache__",
                                 "env A=1 -C . rm -rf build"])
def test_env_con_otra_carpeta_juzga_alli(repo, cmd):
    assert _decide(repo, cmd) is ALLOW


# --- un `__pycache__` fuera de un repo -------------------------------------------------------------------------------

def test_un_pycache_fuera_de_un_repo_se_puede_borrar():
    """Python lo vuelve a escribir solo, y ahí no deja otra cosa que `.pyc`: lo que lleve algo más no se aprueba."""
    root = Path.home() / ".harness-test-repos" / f"loose-{time.time_ns()}"
    try:
        _write(root, "__pycache__/m.cpython-314.pyc", "__pycache__/n.cpython-314.opt-1.pyc", "otro/__pycache__/notas.txt",
               "hondo/__pycache__/sub/m.pyc", "notas/x.txt")
        for cmd, tool in (("rm -rf __pycache__", "Bash"), (f"rm -rf {(root / '__pycache__').as_posix()}", "Bash"),
                          ("Remove-Item -Recurse -Force __pycache__", "PowerShell"), ("cd otro/.. && rm -rf __pycache__", "Bash")):
            assert _decide(root, cmd, tool) is ALLOW, cmd
        for cmd in ("rm -rf otro/__pycache__", "rm -rf hondo/__pycache__", "rm -rf notas", "rm -rf __pycache__ notas", "rm -rf otro",
                    "find . -name __pycache__ -exec rm -rf {} +"):
            assert _decide(root, cmd) is DENY, cmd
    finally:
        _drop_repo(root)


@pytest.mark.parametrize("walk", [guards._PushScan, guards._DeleteScan], ids=["push", "delete"])
@pytest.mark.parametrize("posix", [True, False], ids=["bash", "powershell"])
def test_miles_de_llaves_no_atascan_el_recorrido(walk, posix):
    # Cada `{` abre un bloque; mirar qué palabras van antes de cada una, desde el principio, crece con el cuadrado.
    text = "Remove-Item a " + "{" * 5000
    # CPU time of this process: a busy CI runner with parallel workers stretches the wall clock, not the work done here.
    started = time.process_time()
    try:
        walk(".").scan(text, posix)
    except guards._TooComplex:
        pass
    assert (time.process_time() - started) < 0.15
