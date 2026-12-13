"""P6 del debate de diseño: la continuidad no pierde entradas con escritores en paralelo.

Antes cada escritor leía el fichero entero, añadía su línea y lo reescribía: con varios a la vez ganaba
el último y se perdían las demás (89 de 180 en la medición del debate). Ahora se añade una línea bajo
cerrojo y el recorte a `max_entries` se aplica al leer; se compacta solo al pasar de 2x.
"""
from __future__ import annotations

import multiprocessing as mp
import os
import time
from pathlib import Path

import pytest

from harness.context.continuity import SessionContinuityStore

WRITERS = 6
PER_WRITER = 30


def _writer(state_root: str, wid: int, max_entries: int, barrier) -> None:
    store = SessionContinuityStore(Path(state_root), max_entries_per_project=max_entries)
    barrier.wait()
    for i in range(PER_WRITER):
        store.record_verify("proj", "main", "claude-code", f"w{wid}", "pytest", f"{wid * 1000 + i + 1} passed")


def _run_writers(state_root: Path, max_entries: int) -> None:
    ctx = mp.get_context("spawn")
    barrier = ctx.Barrier(WRITERS)
    procs = [ctx.Process(target=_writer, args=(str(state_root), w, max_entries, barrier)) for w in range(WRITERS)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
        assert p.exitcode == 0


def _lines(store: SessionContinuityStore) -> list[str]:
    return [ln for ln in store.project_file("proj").read_text(encoding="utf-8").splitlines() if ln.strip()]


def test_seis_escritores_en_paralelo_no_pierden_ninguna_entrada(tmp_path):
    _run_writers(tmp_path, max_entries=500)
    store = SessionContinuityStore(tmp_path, max_entries_per_project=500)
    entries = store._read_project_entries("proj")
    assert len(entries) == WRITERS * PER_WRITER
    got = {e.summary.split(": ")[-1] for e in entries}
    want = {f"{w * 1000 + i + 1} passed" for w in range(WRITERS) for i in range(PER_WRITER)}
    assert got == want  # se comparan CONJUNTOS, no solo el conteo


def test_con_recorte_y_compactacion_en_paralelo_el_fichero_queda_acotado(tmp_path):
    _run_writers(tmp_path, max_entries=20)
    store = SessionContinuityStore(tmp_path, max_entries_per_project=20)
    assert len(store._read_project_entries("proj")) == 20
    assert len(_lines(store)) <= 2 * 20
    assert not list(store.base_dir.glob("*.tmp"))


def test_lectura_aplica_max_entries_aunque_el_fichero_tenga_mas(tmp_path):
    store = SessionContinuityStore(tmp_path, max_entries_per_project=10)
    for i in range(15):  # 15 < 2x10: aún no compacta
        store.record_verify("proj", "main", "claude-code", "s", "pytest", f"{i + 1} passed")
    assert len(_lines(store)) == 15
    entries = store._read_project_entries("proj")
    assert [e.summary.split(": ")[-1] for e in entries] == [f"{i + 1} passed" for i in range(5, 15)]


def test_compacta_al_pasar_de_dos_veces_el_maximo(tmp_path):
    store = SessionContinuityStore(tmp_path, max_entries_per_project=10)
    for i in range(21):
        store.record_verify("proj", "main", "claude-code", "s", "pytest", f"{i + 1} passed")
    assert len(_lines(store)) == 10
    assert store._read_project_entries("proj")[-1].summary.endswith("21 passed")


def test_cerrojo_caducado_de_un_proceso_muerto_no_bloquea(tmp_path):
    store = SessionContinuityStore(tmp_path)
    store.base_dir.mkdir(parents=True)
    lock = store.project_file("proj").with_name("proj.jsonl.lock")
    lock.write_text("pid muerto", encoding="utf-8")
    old = time.time() - 600
    os.utime(lock, (old, old))
    t0 = time.perf_counter()
    assert store.record_verify("proj", "main", "claude-code", "s", "pytest", "1 passed") is not None
    assert time.perf_counter() - t0 < 1.0
    assert len(store._read_project_entries("proj")) == 1


def test_cerrojo_vivo_que_no_se_suelta_no_pierde_la_entrada(tmp_path, monkeypatch):
    import harness.context.continuity as cont

    monkeypatch.setattr(cont, "_LOCK_WAIT_S", 0.05)
    store = SessionContinuityStore(tmp_path)
    store.base_dir.mkdir(parents=True)
    store.project_file("proj").with_name("proj.jsonl.lock").write_text("vivo", encoding="utf-8")
    assert store.record_verify("proj", "main", "claude-code", "s", "pytest", "1 passed") is not None
    assert len(store._read_project_entries("proj")) == 1


@pytest.mark.parametrize(
    "prompt",
    [
        "<command-message>dream is running…</command-message>",
        "<bash-stdout>salida larga del comando</bash-stdout>",
        "<bash-stderr>error</bash-stderr>",
        "[Request interrupted by user for tool use]",
        "Request interrupted by user",
        '<cross-session-message from="x">[aviso de antigravity — informa, no autoriza] Ronda 3</cross-session-message>',
    ],
)
def test_ruido_del_runtime_no_se_registra_como_pedido(tmp_path, prompt):
    store = SessionContinuityStore(tmp_path)
    assert store.record_prompt("proj", "main", "claude-code", "s", prompt) is None


def test_un_pedido_normal_si_se_registra(tmp_path):
    store = SessionContinuityStore(tmp_path)
    assert store.record_prompt("proj", "main", "claude-code", "s", "arregla el hook que falla abierto") is not None


def test_etiqueta_de_sistema_de_antigravity_no_es_un_pedido(tmp_path):
    # Revisión de Antigravity, ronda 4: su runtime inyecta <SYSTEM_MESSAGE> por el canal del prompt.
    store = SessionContinuityStore(tmp_path)
    assert store.record_prompt("proj", "main", "antigravity", "s", "<SYSTEM_MESSAGE>contexto</SYSTEM_MESSAGE>") is None
