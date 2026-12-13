"""El registro de cierres."""
from __future__ import annotations

import gzip
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from harness.context import cierres

# Una clave falsa con forma de clave de Anthropic, armada por partes para que el escáner de secretos no la confunda.
CLAVE_FALSA = "sk-" + "ant-" + "abcdefghijklmnop"


# ------------------------------------------------------------------ repos falsos, sin git

def _checkout(raiz: Path, nombre: str, head: str = "ref: refs/heads/claude/x\n") -> Path:
    repo = raiz / nombre
    (repo / ".git" / "refs" / "remotes" / "origin").mkdir(parents=True)
    (repo / ".git" / "HEAD").write_text(head, encoding="utf-8")
    return repo


def _worktree(repo: Path, nombre: str, head: str, commondir: bool = True) -> Path:
    gd = repo / ".git" / "worktrees" / nombre
    gd.mkdir(parents=True)
    (gd / "HEAD").write_text(head, encoding="utf-8")
    if commondir:
        (gd / "commondir").write_text("../..\n", encoding="utf-8")
    wt = repo / ".claude" / "worktrees" / nombre
    wt.mkdir(parents=True)
    (wt / ".git").write_text("gitdir: %s\n" % gd, encoding="utf-8")
    return wt


def test_donde_checkout_principal_subcarpeta_y_rama_con_barras(tmp_path):
    repo = _checkout(tmp_path, "my-app", "ref: refs/heads/claude/a/b\n")
    sub = repo / "src" / "x"
    sub.mkdir(parents=True)
    d = cierres.donde(str(sub))
    assert d["carpeta"] == "my-app" and d["rama"] == "claude/a/b"
    assert Path(d["comun"]) == repo / ".git"


def test_donde_worktree_con_y_sin_commondir(tmp_path):
    repo = _checkout(tmp_path, "harness", "ref: refs/heads/main\n")
    con = _worktree(repo, "w1", "ref: refs/heads/claude/w1\n")
    sin = _worktree(repo, "w2", "ref: refs/heads/claude/w2\n", commondir=False)
    for wt, rama in ((con, "claude/w1"), (sin, "claude/w2")):
        d = cierres.donde(str(wt))
        assert d["carpeta"] == "harness" and d["rama"] == rama
        assert Path(d["comun"]).resolve() == (repo / ".git").resolve()


def test_donde_head_separado_y_sin_git(tmp_path):
    repo = _checkout(tmp_path, "other", "0123456789abcdef0123456789abcdef01234567\n")
    assert cierres.donde(str(repo))["rama"] is None
    suelta = tmp_path / "suelta"
    suelta.mkdir()
    assert cierres.donde(str(suelta)) is None


def test_rama_por_defecto_desde_la_foto_y_sin_foto_desde_los_ficheros(tmp_path):
    repo = _checkout(tmp_path, "web")
    comun = repo / ".git"
    foto = {"repos": {"web": {"carpetas": [str(repo).replace("/", "\\").lower()], "defecto": "trunk"}}}
    assert cierres.rama_por_defecto(str(comun), foto) == "trunk"
    assert cierres.rama_por_defecto(str(comun), None) == "master"
    (comun / "packed-refs").write_text("# pack-refs\nabc123 refs/remotes/origin/main\n", encoding="utf-8")
    assert cierres.rama_por_defecto(str(comun), None) == "main"
    (comun / "refs" / "remotes" / "origin" / "HEAD").write_text("ref: refs/remotes/origin/develop\n",
                                                                 encoding="utf-8")
    assert cierres.rama_por_defecto(str(comun), {"repos": {}}) == "develop"


# ------------------------------------------------------------------ el final del turno

PEDIDO = r"\bB\d{3,}\b"      # un `board.waiting_pattern` de ejemplo


def _transcript(tmp_path: Path, mensajes: list, nombre: str = "t.jsonl") -> str:
    p = tmp_path / nombre
    with p.open("w", encoding="utf-8") as f:
        for m in mensajes:
            f.write(json.dumps(m, ensure_ascii=False) + "\n")
    return str(p)


def _asist(*bloques):
    return {"type": "assistant", "message": {"content": list(bloques)}}


def _texto(t):
    return {"type": "text", "text": t}


def _wrap(ask=None, recap="hice cosas"):
    inp = {"recap": recap}
    if ask is not None:
        inp["ask"] = ask
    return {"type": "tool_use", "name": "mcp__ccd_turn__wrap_up", "input": inp}


def test_siguiente_ultima_linea_con_y_sin_markdown(tmp_path):
    t = _transcript(tmp_path, [
        {"type": "user", "message": {"content": "hola"}},
        _asist(_texto("Hecho.\n**Siguiente:** primero esto\n> - _Siguiente paso:_ abrir el PR cuando pase la suite**\n"
                      "B123 y B0456 esperan; B123 otra vez")),
    ])
    r = cierres.ultimo_turno({"transcript_path": t}, PEDIDO)
    assert r["siguiente"] == "abrir el PR cuando pase la suite"
    assert r["espera"] == ["B123", "B0456"]
    assert cierres.ultimo_turno({"transcript_path": t})["espera"] == []      # sin patrón no se apunta ninguno


@pytest.mark.parametrize("linea", ["Next: open the PR", "**Next step:** open the PR", "> - NEXT: open the PR"])
def test_la_linea_en_ingles_tambien_vale(linea):
    assert cierres.ultimo_turno({"last_assistant_message": "Done.\n" + linea})["siguiente"] == "open the PR"
    assert cierres.ultimo_turno({"last_assistant_message": "Next week: nothing"})["siguiente"] is None


def test_sin_linea_usa_el_ask_del_wrap_up_y_nunca_el_recap(tmp_path):
    t = _transcript(tmp_path, [_asist(_wrap(ask="¿Uno el PR de la web?"), _texto("Listo, sin más."))])
    assert cierres.ultimo_turno({"transcript_path": t})["siguiente"] == "¿Uno el PR de la web?"
    t2 = _transcript(tmp_path, [_asist(_wrap(recap="Siguiente: esto no vale"), _texto("Listo."))], "t2.jsonl")
    assert cierres.ultimo_turno({"transcript_path": t2})["siguiente"] is None


def test_last_assistant_message_gana_a_la_cola(tmp_path):
    t = _transcript(tmp_path, [_asist(_texto("Siguiente: el de la cola"))])
    r = cierres.ultimo_turno({"transcript_path": t, "last_assistant_message": "Siguiente: el del payload B777"}, PEDIDO)
    assert r["siguiente"] == "el del payload B777" and r["espera"] == ["B777"]


def test_espera_como_mucho_cinco():
    r = cierres.ultimo_turno({"last_assistant_message": " ".join("B%03d" % i for i in range(1, 9))}, PEDIDO)
    assert r["espera"] == ["B001", "B002", "B003", "B004", "B005"]


def test_sin_texto_ni_transcript_da_vacio():
    assert cierres.ultimo_turno({}) == {"siguiente": None, "espera": []}


@pytest.mark.parametrize("entrada,salida", [
    ("corto", None),
    ("<siguiente paso aquí>", None),
    ("NO RESPONSE REQUESTED por ahora", None),
    ("Continuar siguiente tarea del plan", None),
    ("revisar cambios sin commit pendientes", None),
    ("Continue with the next task of the plan", None),
    ("review the uncommitted changes (3)", None),
    ("  abrir   el   PR  ", "abrir el PR"),
    ("x" * 130, "x" * 119 + "…"),
    ("rotar " + CLAVE_FALSA + " ya", "rotar [REDACTED_ANTHROPIC] ya"),
])
def test_validar(entrada, salida):
    assert cierres.validar(entrada) == salida


# ------------------------------------------------------------------ escribir y leer

@pytest.fixture
def rutas(tmp_path, monkeypatch):
    monkeypatch.setenv("TABLERO_CIERRES", str(tmp_path / "estado" / "cierres.jsonl"))
    monkeypatch.setenv("TABLERO_ARCHIVO", str(tmp_path / "archivo"))
    monkeypatch.setenv("TABLERO_DIR", str(tmp_path / "tablero"))
    return tmp_path


def _lineas(rutas):
    p = rutas / "estado" / "cierres.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def test_registra_una_linea_v1_y_no_repite_si_no_cambia(rutas):
    repo = _checkout(rutas, "my-app", "ref: refs/heads/master\n")
    wt = _worktree(repo, "x", "ref: refs/heads/claude/x\n")
    pl = {"last_assistant_message": "Siguiente: abrir el PR cuando pase la suite"}
    assert cierres.registrar(str(wt), "s1", pl) is True
    assert cierres.registrar(str(wt), "s1", pl) is False
    ls = _lineas(rutas)
    assert len(ls) == 1
    assert ls[0]["v"] == 1 and ls[0]["carpeta"] == "my-app" and ls[0]["rama"] == "claude/x"
    assert ls[0]["sesion"] == "s1" and ls[0]["siguiente"] == "abrir el PR cuando pase la suite"
    assert ls[0]["espera"] == [] and ls[0]["t"]
    assert cierres.registrar(str(wt), "s1", {"last_assistant_message": "Siguiente: otra cosa distinta"}) is True
    assert cierres.registrar(str(wt), "s2", pl) is True
    assert len(_lineas(rutas)) == 3


def test_no_escribe_en_rama_por_defecto_ni_en_head_separado_ni_sin_git(rutas):
    repo = _checkout(rutas, "other", "ref: refs/heads/master\n")
    pl = {"last_assistant_message": "Siguiente: algo que hacer luego"}
    assert cierres.registrar(str(repo), "s1", pl) is False
    sep = _worktree(repo, "d", "0123456789abcdef0123456789abcdef01234567\n")
    assert cierres.registrar(str(sep), "s1", pl) is False
    suelta = rutas / "suelta"
    suelta.mkdir()
    assert cierres.registrar(str(suelta), "s1", pl) is False
    assert _lineas(rutas) == []


def test_usa_la_rama_por_defecto_de_la_foto(rutas):
    repo = _checkout(rutas, "web", "ref: refs/heads/trunk\n")
    (rutas / "tablero").mkdir()
    foto = {"version": 1, "repos": {"web": {"carpetas": [str(repo).replace("/", "\\").lower()],
                                                    "defecto": "trunk"}}}
    (rutas / "tablero" / "foto.json").write_text(json.dumps(foto), encoding="utf-8")
    assert cierres.registrar(str(repo), "s1", {"last_assistant_message": "Siguiente: algo más largo"}) is False


def test_no_lanza_procesos(rutas, monkeypatch):
    wt = _worktree(_checkout(rutas, "harness", "ref: refs/heads/main\n"), "y", "ref: refs/heads/claude/y\n")

    def prohibido(*a, **k):
        raise AssertionError("Stop no lanza procesos")
    monkeypatch.setattr(subprocess, "Popen", prohibido)
    monkeypatch.setattr(subprocess, "run", prohibido)
    monkeypatch.setattr(os, "system", prohibido)
    assert cierres.registrar(str(wt), "s1", {"last_assistant_message": "Siguiente: algo más largo"}) is True


def test_cerrojo_ocupado_un_segundo_no_escribe(rutas):
    wt = _worktree(_checkout(rutas, "harness", "ref: refs/heads/main\n"), "y", "ref: refs/heads/claude/y\n")
    (rutas / "estado").mkdir()
    lock = rutas / "estado" / "cierres.jsonl.lock"
    lock.write_text("otro")
    t0 = time.monotonic()
    assert cierres.registrar(str(wt), "s1", {"last_assistant_message": "Siguiente: algo más largo"}) is False
    assert 0.9 <= time.monotonic() - t0 < 1.8
    assert _lineas(rutas) == [] and lock.exists()


def test_leer_salta_lineas_rotas_y_la_ultima_a_medias(rutas):
    p = rutas / "c.jsonl"
    p.write_text('{"v": 1, "rama": "a"}\n{roto\n{"v": 1, "rama": "b"}\n{"v": 1, "ra', encoding="utf-8")
    assert [c["rama"] for c in cierres.leer(str(p))] == ["a", "b"]
    assert cierres.leer(str(rutas / "no-existe.jsonl")) == []


def test_rota_a_2_mb_hacia_el_archivo_sin_borrar(rutas):
    wt = _worktree(_checkout(rutas, "harness", "ref: refs/heads/main\n"), "y", "ref: refs/heads/claude/y\n")
    (rutas / "estado").mkdir()
    grande = rutas / "estado" / "cierres.jsonl"
    linea = json.dumps({"v": 1, "rama": "vieja", "relleno": "x" * 200}) + "\n"
    grande.write_text(linea * (2 * 1024 * 1024 // len(linea) + 2), encoding="utf-8", newline="\n")
    tam = grande.stat().st_size
    assert cierres.registrar(str(wt), "s1", {"last_assistant_message": "Siguiente: algo más largo"}) is True
    gz = list((rutas / "archivo" / "cierres").glob("cierres-*.jsonl.gz"))
    assert len(gz) == 1
    with gzip.open(gz[0], "rb") as f:
        assert len(f.read()) == tam
    assert [c["rama"] for c in _lineas(rutas)] == ["claude/y"]


FIXTURE = Path(__file__).parent / "fixtures" / "cierres_v1.jsonl"


def _escribir_fixture(raiz: Path, monkeypatch) -> list[str]:
    """Escribe el registro de contrato con `registrar` sobre repos falsos y devuelve sus líneas."""
    monkeypatch.setenv("TABLERO_CIERRES", str(raiz / "contrato.jsonl"))
    monkeypatch.setenv("TABLERO_DIR", str(raiz / "sin-foto"))
    m = _worktree(_checkout(raiz, "my-app", "ref: refs/heads/master\n"), "x", "ref: refs/heads/claude/x\n")
    h = _worktree(_checkout(raiz, "harness", "ref: refs/heads/main\n"), "y", "ref: refs/heads/claude/tablero\n")
    cierres.registrar(str(m), "sesion-app", {"last_assistant_message": "Siguiente: abrir el PR cuando pase la suite"})
    cierres.registrar(str(h), "sesion-harness", {"last_assistant_message": "Espero tu decisión en B123 y B124."},
                      patron_espera=PEDIDO)
    return (raiz / "contrato.jsonl").read_text(encoding="utf-8").splitlines()


def test_deja_el_fixture_de_contrato(tmp_path, monkeypatch):
    """`tests/fixtures/cierres_v1.jsonl` sale de `registrar`; el ecosistema lo copia y lo lee. Con
    `CIERRES_REGENERAR=1` se vuelve a escribir."""
    nuevas = _escribir_fixture(tmp_path, monkeypatch)
    if os.environ.get("CIERRES_REGENERAR") == "1":
        FIXTURE.write_text("// escrito por harness/tests/test_cierres.py (cierres.registrar); el ecosistema lo copia "
                           "a observability/fixtures/cierres_v1.jsonl\n" + "\n".join(nuevas) + "\n", encoding="utf-8")
    lineas = FIXTURE.read_text(encoding="utf-8").splitlines()
    assert lineas[0].startswith("// ")
    filas = [json.loads(l) for l in lineas[1:]]
    assert len(filas) == len(nuevas) == 2
    for f, n in zip(filas, (json.loads(x) for x in nuevas)):
        assert set(f) == set(n) == {"v", "t", "carpeta", "rama", "sesion", "siguiente", "espera"}
        assert {k: f[k] for k in f if k != "t"} == {k: n[k] for k in n if k != "t"}
    assert filas[1]["siguiente"] is None and filas[1]["espera"] == ["B123", "B124"]
