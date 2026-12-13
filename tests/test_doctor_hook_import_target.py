"""Ronda 2 de la Tarea 17 (C5): `doctor` `hook_import_target` comprueba qué `harness` importa la orden desplegada.

Los hooks corren `"{python}" -X utf8 -P -m harness._hook_entry` sin `PYTHONPATH`. Si ese intérprete no encuentra
`harness` (p. ej. se desplegó desde un clon sin `pip install -e .`), con `onFailure: "block"` el agente se queda sin
herramientas; si importa otro checkout, los hooks corren otro código. `conduct_probes` no lo ve, porque fija
`PYTHONPATH=<code_root>`."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from harness.execution.paths import HarnessPaths
from harness.observability import doctor
from harness.tools import deploy

REPO = Path(__file__).resolve().parents[1]
DEPLOYED = deploy.deploy_code_root(REPO).resolve()  # lo que se despliega: el checkout principal si REPO es un worktree


def _paths(tmp_path: Path, code_root: Path = REPO) -> HarnessPaths:
    return HarnessPaths(code_root, tmp_path / "state", tmp_path / "memory", tmp_path / "data")


def _fake_run(monkeypatch, *, rc: int = 0, stdout: str = "", stderr: str = "", seen: list | None = None):
    """Sustituye solo la sonda de importación; el resto (el `git` de `deploy_code_root`) corre de verdad."""
    real = subprocess.run

    def run(argv, **kw):
        if deploy.HOOK_IMPORT_PROBE not in argv:
            return real(argv, **kw)
        if seen is not None:
            seen.append((argv, kw))
        return subprocess.CompletedProcess(argv, rc, stdout, stderr)

    monkeypatch.setattr(deploy.subprocess, "run", run)


def test_registro_maquina_y_fuera_de_ci():
    spec = doctor.CHECKS["hook_import_target"]
    assert not spec.optional and spec.machine
    assert "hook_import_target" not in {s.name for s in doctor.select_checks(ci=True)}


def test_la_sonda_es_la_orden_desplegada_sin_pythonpath(tmp_path, monkeypatch):
    seen: list = []
    monkeypatch.setenv("PYTHONPATH", str(REPO))
    monkeypatch.setenv("PYTHONNOUSERSITE", "1")
    _fake_run(monkeypatch, stdout=f"{REPO / 'harness' / '__init__.py'}\n", seen=seen)
    root, detail = deploy.hook_import_target("C:\\py\\python.exe")
    assert root == REPO.resolve(), detail
    argv, kw = seen[0]
    assert argv == ["C:\\py\\python.exe", "-X", "utf8", "-P", "-c", deploy.HOOK_IMPORT_PROBE]
    assert "PYTHONPATH" not in kw["env"] and kw["env"]["PYTHONNOUSERSITE"] == "1"  # el resto, como en el entorno real
    assert Path(kw["cwd"]).resolve() != REPO.resolve()  # carpeta neutra: `-P` ya no mira el cwd, pero ni así


def test_verde_si_importa_el_code_root(tmp_path, monkeypatch):
    _fake_run(monkeypatch, stdout=f"{DEPLOYED / 'harness' / '__init__.py'}\n")
    r = doctor._check_hook_import_target(_paths(tmp_path))
    assert r.ok and not r.warn, r.detail


def test_rojo_si_no_encuentra_harness(tmp_path, monkeypatch):
    _fake_run(monkeypatch, rc=1, stderr="ModuleNotFoundError: No module named 'harness'\n")
    r = doctor._check_hook_import_target(_paths(tmp_path))
    assert not r.ok
    assert "No module named 'harness'" in r.detail and f"py -m pip install -e {DEPLOYED}" in r.detail


def test_rojo_si_importa_otro_checkout(tmp_path, monkeypatch):
    other = tmp_path / "otro" / "harness" / "__init__.py"
    _fake_run(monkeypatch, stdout=f"{other}\n")
    r = doctor._check_hook_import_target(_paths(tmp_path))
    assert not r.ok
    assert str(other.parents[1]) in r.detail and f"py -m pip install -e {DEPLOYED}" in r.detail


def test_intérprete_real_contra_una_carpeta_que_no_es_la_suya(tmp_path):
    # Sin monkeypatch: el intérprete real importa el `harness` que tenga instalado (o ninguno), nunca `tmp_path`.
    r = doctor._check_hook_import_target(_paths(tmp_path, code_root=tmp_path))
    assert not r.ok and "pip install -e" in r.detail, r.detail


def test_doctor_usa_el_mismo_intérprete_que_las_plantillas(tmp_path, monkeypatch):
    seen: list = []
    _fake_run(monkeypatch, stdout=f"{REPO / 'harness' / '__init__.py'}\n", seen=seen)
    doctor._check_hook_import_target(_paths(tmp_path))
    assert seen[0][0][0] == sys.executable  # `{python}` de `deploy` es `sys.executable`


def _git(*args, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True)


def _toy_worktree(tmp_path: Path) -> tuple[Path, Path]:
    """`(checkout principal, worktree)` de juguete: desde el worktree, `deploy_code_root` es el principal."""
    main = tmp_path / "main"
    main.mkdir()
    _git("init", "-q", "-b", "main", cwd=main)
    _git("-c", "user.email=t@example.com", "-c", "user.name=T", "commit", "-q", "--allow-empty", "-m", "init", cwd=main)
    wt = tmp_path / "wt"
    _git("worktree", "add", "-q", str(wt), "-b", "rama", cwd=main)
    return main, wt


def test_desde_un_worktree_compara_con_el_checkout_principal(tmp_path, monkeypatch):
    # Lo que rellena `{code_root}` y lo que se despliega es el principal (`deploy_code_root`), no el worktree.
    main, wt = _toy_worktree(tmp_path)
    assert deploy.deploy_code_root(wt).resolve() == main.resolve()
    _fake_run(monkeypatch, stdout=f"{main / 'harness' / '__init__.py'}\n")
    r = doctor._check_hook_import_target(_paths(tmp_path, code_root=wt))
    assert r.ok, r.detail


def test_desde_un_worktree_otro_paquete_sale_rojo(tmp_path, monkeypatch):
    main, wt = _toy_worktree(tmp_path)
    other = tmp_path / "otro" / "harness" / "__init__.py"
    _fake_run(monkeypatch, stdout=f"{other}\n")
    r = doctor._check_hook_import_target(_paths(tmp_path, code_root=wt))
    assert not r.ok and str(main.resolve()) in r.detail, r.detail


def test_la_comparacion_ignora_mayusculas_y_el_tipo_de_barra(tmp_path, monkeypatch):
    # En Windows `C:\X\Repo` y `c:/x/repo` son la misma carpeta: no puede salir rojo por cómo se escribe la ruta.
    repo = tmp_path / "Repo"
    (repo / "harness").mkdir(parents=True)
    printed = str(repo / "harness" / "__init__.py").upper().replace("\\", "/")
    _fake_run(monkeypatch, stdout=printed + "\n")
    r = doctor._check_hook_import_target(_paths(tmp_path, code_root=Path(str(repo).lower())))
    assert r.ok, r.detail
