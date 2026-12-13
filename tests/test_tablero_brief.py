"""El brief del tablero en SessionStart."""
from __future__ import annotations

import copy
import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from harness.context import tablero_brief as tb

FOTO_V1 = Path(__file__).parent / "fixtures" / "foto_v1.json"
GEN = datetime.fromisoformat("2026-12-10T15:00:00-05:00")   # `generado` de la foto de contrato


def _foto_base() -> dict:
    return json.loads(FOTO_V1.read_text(encoding="utf-8"))


class _Lanzador:
    def __init__(self):
        self.veces = 0

    def __call__(self):
        self.veces += 1


@pytest.fixture
def entorno(tmp_path):
    """Una carpeta del tablero, un registro de cierres y el checkout de app con un worktree en `claude/curso`."""
    raiz = tmp_path / "u"
    repo = raiz / "my-app"
    (repo / ".git").mkdir(parents=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/master\n", encoding="utf-8")
    gd = repo / ".git" / "worktrees" / "curso"
    gd.mkdir(parents=True)
    (gd / "HEAD").write_text("ref: refs/heads/claude/curso\n", encoding="utf-8")
    (gd / "commondir").write_text("../..\n", encoding="utf-8")
    wt = repo / ".claude" / "worktrees" / "curso"
    wt.mkdir(parents=True)
    (wt / ".git").write_text("gitdir: %s\n" % gd, encoding="utf-8")
    d = tmp_path / "tablero"
    d.mkdir()
    return {"dir": d, "cierres": tmp_path / "cierres.jsonl", "repo": repo, "wt": wt, "lanzar": _Lanzador()}


def _foto_para(e: dict, foto: dict | None = None) -> dict:
    """La foto de contrato con sus carpetas apuntando al repo falso."""
    f = copy.deepcopy(foto or _foto_base())
    f["repos"]["app"]["carpetas"] = [str(e["repo"]).replace("/", "\\").lower(),
                                        str(e["wt"]).replace("/", "\\").lower()]
    return f


def _escribir(e: dict, foto: dict) -> None:
    (e["dir"] / "foto.json").write_text(json.dumps(foto, ensure_ascii=False), encoding="utf-8")


def _brief(e: dict, cwd=None, ahora=None, sesion="s-nueva"):
    return tb.brief(str(cwd or e["wt"]), sesion, foto_dir=str(e["dir"]), cierres_ruta=str(e["cierres"]),
                    lanzar=e["lanzar"], ver="board show", ahora=ahora or GEN + timedelta(minutes=4))


def test_brief_de_la_foto_de_contrato_en_su_orden(entorno):
    _escribir(entorno, _foto_para(entorno))
    lineas = _brief(entorno).splitlines()
    assert lineas[0].startswith("[board app · snapshot ") and "(4 min ago)" in lineas[0]
    assert lineas[1].startswith("Your branch claude/curso: ") and "next: abrir el PR cuando pase la suite" in lineas[1]
    assert lineas[2].startswith('Request without a branch: E001 "')
    assert lineas[3] == "Waiting for the owner: 1 request; see `board show`"
    filas = [l for l in lineas if l.startswith("- ")]
    # prioridad: roja, lista, espera-dueno, en-curso, parada, abierta; ni la rama propia ni las unidas
    assert [l.split(" · ")[0] for l in filas] == ["- red", "- ready", "- stalled", "- stalled"]
    assert filas[0] == "- red · claude/roja · PR #31 checks failing · touches app/ui (your branch too), tests"
    assert "touches" not in filas[2]                     # parada sin archivos
    assert "quiet for 20 d" in filas[3]
    assert all(len(l) <= 160 for l in lineas) and len(lineas) <= 15
    assert entorno["lanzar"].veces == 0


def test_recorta_a_15_sin_perder_cabecera_rama_propia_ni_encargos(entorno):
    foto = _foto_para(entorno)
    for i in range(30):
        foto["filas"].append(dict(foto["filas"][3], clave="app@claude/p%02d" % i, rama="claude/p%02d" % i))
    _escribir(entorno, foto)
    lineas = _brief(entorno).splitlines()
    assert len(lineas) == 15
    assert lineas[0].startswith("[board app") and lineas[1].startswith("Your branch claude/curso")
    assert lineas[2].startswith("Request without a branch")
    assert lineas[-1].startswith("… and ") and lineas[-1].endswith("more rows; see `board show`")
    n = int(lineas[-1].split()[2])
    assert n == 4 + 30 - sum(1 for l in lineas if l.startswith("- "))   # roja, lista, parada, vieja y las 30


def test_sin_foto_avisa_y_lanza(entorno):
    assert _brief(entorno) == "[board] no snapshot yet: it is being generated; see `board show`"
    assert entorno["lanzar"].veces == 1


def test_foto_vieja_lanza_sin_esperar_y_da_el_brief(entorno):
    _escribir(entorno, _foto_para(entorno))
    out = _brief(entorno, ahora=GEN + timedelta(minutes=40))
    assert out.startswith("[board app") and "(40 min ago)" in out.splitlines()[0]
    assert entorno["lanzar"].veces == 1


def test_sello_de_menos_de_15_min_no_relanza(entorno):
    _escribir(entorno, _foto_para(entorno))
    ahora = GEN + timedelta(minutes=40)
    sello = entorno["dir"] / "lanzado"
    sello.write_text("")
    hace5 = (ahora - timedelta(minutes=5)).timestamp()
    os.utime(sello, (hace5, hace5))
    _brief(entorno, ahora=ahora)
    assert entorno["lanzar"].veces == 0
    hace20 = (ahora - timedelta(minutes=20)).timestamp()
    os.utime(sello, (hace20, hace20))
    _brief(entorno, ahora=ahora)
    assert entorno["lanzar"].veces == 1
    assert abs(sello.stat().st_mtime - ahora.timestamp()) < 5      # al lanzar, toca el sello


def test_version_distinta_una_linea_y_nada_lanzado(entorno):
    foto = _foto_para(entorno)
    foto["version"] = 2
    _escribir(entorno, foto)
    assert _brief(entorno, ahora=GEN + timedelta(hours=3)) == \
        "[board] the snapshot has a format this harness does not read (version 2); see `board show`"
    assert entorno["lanzar"].veces == 0


def test_foto_que_no_se_puede_leer_dice_ocupada_sin_lanzar(entorno, monkeypatch):
    _escribir(entorno, _foto_para(entorno))
    llamadas = []
    real = tb._abrir_foto

    def ocupada(ruta):
        llamadas.append(ruta)
        raise PermissionError("en uso")
    monkeypatch.setattr(tb, "_abrir_foto", ocupada)
    assert _brief(entorno) == "[board] the snapshot is busy; see `board show`"
    assert len(llamadas) == 3 and entorno["lanzar"].veces == 0
    monkeypatch.setattr(tb, "_abrir_foto", real)


def test_rama_propia_desde_el_cierre_mas_nuevo_por_carpeta_y_rama(entorno):
    _escribir(entorno, _foto_para(entorno))
    t_nuevo = (GEN + timedelta(minutes=2)).isoformat()
    with open(entorno["cierres"], "w", encoding="utf-8") as f:
        for c in ({"v": 1, "t": t_nuevo, "carpeta": "harness", "rama": "claude/curso", "sesion": "x",
                   "siguiente": "de otro repo, no cuenta", "espera": []},
                  {"v": 1, "t": (GEN - timedelta(hours=5)).isoformat(), "carpeta": "my-app",
                   "rama": "claude/curso", "sesion": "y", "siguiente": "viejo, la foto es más nueva", "espera": []}):
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    assert "abrir el PR cuando pase la suite" in _brief(entorno).splitlines()[1]
    with open(entorno["cierres"], "a", encoding="utf-8") as f:
        f.write(json.dumps({"v": 1, "t": t_nuevo, "carpeta": "my-app", "rama": "claude/curso",
                            "sesion": "y", "siguiente": "rebasar antes de unir", "espera": []}) + "\n")
        f.write('{"v": 1, "t": "roto')
    linea = _brief(entorno).splitlines()[1]
    assert "next: rebasar antes de unir" in linea


def test_rama_sin_fila_pero_con_cierre_y_rama_sin_nada(entorno):
    foto = _foto_para(entorno)
    foto["filas"] = [f for f in foto["filas"] if f["rama"] != "claude/curso"]
    _escribir(entorno, foto)
    assert not any(l.startswith("Your branch") for l in _brief(entorno).splitlines())
    with open(entorno["cierres"], "w", encoding="utf-8") as f:
        f.write(json.dumps({"v": 1, "t": GEN.isoformat(), "carpeta": "my-app", "rama": "claude/curso",
                            "sesion": "y", "siguiente": "probar en la máquina limpia", "espera": []}) + "\n")
    assert _brief(entorno).splitlines()[1].startswith("Your branch claude/curso: next: probar en la máquina limpia")


def test_cwd_fuera_de_los_repos_da_vacio_y_frontera_de_carpeta(entorno, tmp_path):
    _escribir(entorno, _foto_para(entorno))
    fuera = tmp_path / "otra"
    fuera.mkdir()
    assert _brief(entorno, cwd=fuera) == ""
    vecina = tmp_path / "u" / "my-app-data"       # empieza igual, pero es otra carpeta
    vecina.mkdir(parents=True)
    assert _brief(entorno, cwd=vecina) == ""
    assert entorno["lanzar"].veces == 0


def test_bandeja_ilegible_lo_dice(entorno):
    foto = _foto_para(entorno)
    foto["cajas"]["dueno"] = {"total": None, "visibles": [], "mas": 0, "error": "no se pudo leer la bandeja"}
    _escribir(entorno, foto)
    assert "Waiting for the owner: the inbox could not be read; see `board show`" in _brief(entorno).splitlines()


def test_con_foto_fresca_no_lanza_procesos(entorno, monkeypatch):
    import subprocess
    _escribir(entorno, _foto_para(entorno))

    def prohibido(*a, **k):
        raise AssertionError("el brief con foto fresca no lanza procesos")
    monkeypatch.setattr(subprocess, "Popen", prohibido)
    assert _brief(entorno)


def test_sin_comando_de_regenerar_no_promete_nada_ni_lanza(entorno, monkeypatch):
    """`[board]` sin `refresh` ni `view_command`: la foto la pone otro a su ritmo."""
    import subprocess

    def prohibido(*a, **k):
        raise AssertionError("sin board.refresh no se lanza nada")
    monkeypatch.setattr(subprocess, "Popen", prohibido)

    def brief(ahora=GEN + timedelta(hours=2)):
        return tb.brief(str(entorno["wt"]), "s", foto_dir=str(entorno["dir"]), cierres_ruta=str(entorno["cierres"]), ahora=ahora)
    assert brief() == "[board] no snapshot yet"
    _escribir(entorno, _foto_para(entorno))
    assert "(2 h ago)" in brief() and "see `" not in brief()
    assert not (entorno["dir"] / "lanzado").exists()
    assert tb.lanzar_generar(()) is False


def test_el_comando_se_lanza_suelto_con_el_interprete_del_gancho(tmp_path, monkeypatch):
    import subprocess
    import sys
    visto = []
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **k: visto.append((cmd, k)))
    assert tb.lanzar_generar(("{python}", "-m", "boardgen", "run"), tmp_path) is True
    (cmd, k), = visto
    assert cmd == [sys.executable, "-m", "boardgen", "run"] and k["cwd"] == str(tmp_path)
    assert k["stdin"] == k["stdout"] == k["stderr"] == subprocess.DEVNULL
    tb.lanzar_generar(("boardgen",))
    assert visto[1][1]["cwd"] == str(Path.home())


# ---------------------------------------------------------------- AGENTS.md y carpetas

AGENTS_MASTER = "".join("línea %d\n" % i for i in range(132))   # la huella de foto_v1.json


def test_avisa_si_el_agents_md_de_la_carpeta_no_es_el_de_master(entorno):
    _escribir(entorno, _foto_para(entorno))
    (entorno["wt"] / "AGENTS.md").write_text("".join("vieja %d\n" % i for i in range(268)), encoding="utf-8")
    lineas = _brief(entorno).splitlines()
    assert lineas[1] == ("AGENTS.md in this folder is not the one in origin/master (268 lines; that one has 132): "
                         "it may be old, follow the one in master")
    assert lineas[2].startswith("Your branch claude/curso")


def test_mismo_agents_md_con_crlf_no_avisa(entorno):
    _escribir(entorno, _foto_para(entorno))
    (entorno["wt"] / "AGENTS.md").write_bytes(AGENTS_MASTER.replace("\n", "\r\n").encode("utf-8"))
    assert not any(l.startswith("AGENTS.md") for l in _brief(entorno).splitlines())


def test_si_tu_rama_cambia_el_agents_md_lo_dice_asi(entorno):
    foto = _foto_para(entorno)
    for f in foto["filas"]:
        if f["rama"] == "claude/curso":
            f["archivos"] = ["AGENTS.md", "app/ui/panel.py"]
    _escribir(entorno, foto)
    (entorno["wt"] / "AGENTS.md").write_text("otra cosa\n", encoding="utf-8")
    assert "AGENTS.md: your branch changes it (1 lines; origin/master has 132)" in _brief(entorno).splitlines()


def test_sin_agents_md_local_o_sin_huella_no_avisa(entorno):
    foto = _foto_para(entorno)
    _escribir(entorno, foto)
    assert not any(l.startswith("AGENTS.md") for l in _brief(entorno).splitlines())   # la carpeta no lo tiene
    foto["repos"]["app"].pop("agents_md")
    _escribir(entorno, foto)
    (entorno["wt"] / "AGENTS.md").write_text("x\n", encoding="utf-8")
    assert not any(l.startswith("AGENTS.md") for l in _brief(entorno).splitlines())


def test_las_carpetas_de_una_rama_sin_rama_propia_no_dicen_tambien(entorno, tmp_path):
    _escribir(entorno, _foto_para(entorno))
    out = _brief(entorno, cwd=entorno["repo"])        # checkout principal: rama master, sin fila propia
    roja = next(l for l in out.splitlines() if l.startswith("- red"))
    assert roja.endswith(" · touches app/ui, tests")



def test_worktree_creado_despues_de_la_foto_mira_su_propio_agents_md(entorno):
    # la foto solo conoce el checkout principal; la raíz es la del `.git` más cercano
    foto = _foto_para(entorno)
    foto["repos"]["app"]["carpetas"] = [str(entorno["repo"]).lower()]
    _escribir(entorno, foto)
    (entorno["repo"] / "AGENTS.md").write_text(AGENTS_MASTER, encoding="utf-8")
    (entorno["wt"] / "AGENTS.md").write_text("del worktree\n", encoding="utf-8")
    assert any(l.startswith("AGENTS.md in this folder") for l in _brief(entorno).splitlines())



def test_agents_md_no_ocupa_hueco_de_carpeta(entorno):
    # AGENTS.md ya tiene su propia línea
    foto = _foto_para(entorno)
    for f in foto["filas"]:
        if f["rama"] == "claude/roja":
            f["archivos"] = ["AGENTS.md", "app/ui/main.py", "tests/a.py", "docs/b.md"]
    _escribir(entorno, foto)
    roja = next(l for l in _brief(entorno).splitlines() if l.startswith("- red"))
    assert roja.endswith("touches app/ui (your branch too), tests, docs")


def test_generado_sin_zona_horaria_cuenta_como_foto_vieja(entorno):
    foto = _foto_para(entorno)
    foto["generado"] = "2026-12-10T15:00:00"
    _escribir(entorno, foto)
    out = _brief(entorno)
    assert out.startswith("[board app")
    assert entorno["lanzar"].veces == 1


@pytest.mark.parametrize("total", ["19", [], {"n": 1}, True])
def test_total_del_dueno_que_no_es_numero_es_bandeja_ilegible(entorno, total):
    foto = _foto_para(entorno)
    foto["cajas"]["dueno"]["total"] = total
    _escribir(entorno, foto)
    assert "Waiting for the owner: the inbox could not be read; see `board show`" in _brief(entorno).splitlines()


def test_la_carpeta_de_la_foto_sale_de_un_solo_sitio(tmp_path, monkeypatch):
    from harness.context import cierres

    monkeypatch.setenv("TABLERO_DIR", str(tmp_path / "t"))
    assert tb.ruta_dir() == cierres.ruta_foto().parent
    monkeypatch.delenv("TABLERO_DIR")
    monkeypatch.delenv("TABLERO_CIERRES")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    monkeypatch.delenv("HARNESS_STATE_ROOT", raising=False)
    assert tb.ruta_dir() == cierres.ruta_foto().parent == tmp_path / "lad" / "harness" / "tablero"
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "st"))     # un estado aislado tampoco toca el tablero real
    assert tb.ruta_dir() == tmp_path / "st" / "tablero" and cierres.ruta_cierres() == tmp_path / "st" / "cierres.jsonl"
