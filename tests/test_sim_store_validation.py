"""SIM: el almacén rechaza fichas sin predicción o sin resultado y `sim seed` siembra todas las constantes."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.__main__ import main as cli_main
from harness.context.master_watch import MASTER_WATCH_SIM_ENTRIES
from harness.context.sim import SimEntry, SimStore
from harness.context.tablero_brief import TABLERO_SIM_ENTRIES
from harness.governance.guards import EXTENDED_SIM_ENTRIES
from harness.governance.prepush import PREPUSH_SIM_ENTRIES
from harness.governance.refs_watch import REFS_WATCH_SIM_ENTRIES
from harness.verification.sim_owner_turns import OWNER_TURN_SIM_ENTRIES


def _entry(prediction: str = "p90 < 5 ms", observed: str = "p90 0,4 ms", sim_id: str = "SIM-T1") -> SimEntry:
    return SimEntry(sim_id, "governance", "g", "problema", "cambio", prediction, observed, "m1", "cond")


def test_append_rejects_empty_prediction(tmp_path: Path) -> None:
    store = SimStore(tmp_path / "sim.jsonl")
    for bad in ("", "   "):
        with pytest.raises(ValueError, match="prediction"):
            store.append(_entry(prediction=bad))
    assert store.load_all() == []


def test_append_rejects_empty_observed_outcome(tmp_path: Path) -> None:
    store = SimStore(tmp_path / "sim.jsonl")
    for bad in ("", "  \n"):
        with pytest.raises(ValueError, match="observed_outcome"):
            store.append(_entry(observed=bad))
    assert store.load_all() == []


def test_pending_entry_must_say_pending_and_why(tmp_path: Path) -> None:
    store = SimStore(tmp_path / "sim.jsonl")
    with pytest.raises(ValueError, match="pending"):
        store.append(_entry(observed="pending"))  # sin porqué
    with pytest.raises(ValueError, match="pending"):
        store.append(_entry(observed="Pending:   "))
    with pytest.raises(ValueError, match="pending"):
        store.append(_entry(observed="pendiente"))  # como las fichas que ya están en disco
    store.append(_entry(observed="pending: no real pushes yet"))
    store.append(_entry(observed="pendiente: sin pushes reales todavía", sim_id="SIM-T2"))
    assert len(store.load_all()) == 2


def test_valid_entry_is_appended(tmp_path: Path) -> None:
    store = SimStore(tmp_path / "sim.jsonl")
    store.append(_entry())
    assert [e.id for e in store.load_all()] == ["SIM-T1"]


def test_sim_seed_seeds_every_code_constant(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HARNESS_MEMORY_ROOT", str(tmp_path / "mem"))
    monkeypatch.setenv("HARNESS_OVERLAY", "none")  # solo las fichas del núcleo; las de plugins: test_plugins
    assert cli_main(["sim", "seed"]) == 0
    assert cli_main(["sim", "seed"]) == 0  # idempotente
    entries = SimStore(tmp_path / "mem" / "sim" / "entries.jsonl").load_all()
    expected = {
        e.id
        for e in (*EXTENDED_SIM_ENTRIES, *OWNER_TURN_SIM_ENTRIES, *PREPUSH_SIM_ENTRIES, *REFS_WATCH_SIM_ENTRIES,
                  *TABLERO_SIM_ENTRIES,
                  *MASTER_WATCH_SIM_ENTRIES)
    }
    assert {e.id for e in entries} == expected
    assert len(entries) == len(expected)  # sin duplicados
    assert {"SIM-021", "SIM-024", "SIM-025", "SIM-026", "SIM-030", "SIM-031", "SIM-032", "SIM-033"} <= expected
    assert not {f"SIM-0{n}" for n in range(15, 21)} & expected  # las SIM-015..020 son de un plugin de capa
    assert "SIM-022" not in expected  # el puente a v1 se retiró en la Ola 4.3 (T4)


def test_sim_seed_does_not_rewrite_existing_ids(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HARNESS_MEMORY_ROOT", str(tmp_path / "mem"))
    monkeypatch.setenv("HARNESS_OVERLAY", "none")  # solo las fichas del núcleo; las de plugins: test_plugins
    store = SimStore(tmp_path / "mem" / "sim" / "entries.jsonl")
    store.append(_entry(observed="resultado medido a mano", sim_id="SIM-021"))
    assert cli_main(["sim", "seed"]) == 0
    assert store.get("SIM-021").observed_outcome == "resultado medido a mano"
    assert [e.id for e in store.load_all()].count("SIM-021") == 1
