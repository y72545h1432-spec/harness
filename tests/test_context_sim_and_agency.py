from __future__ import annotations

from pathlib import Path

from harness.context.agency import compact_tool_output
from harness.context.sim import SimEntry, SimStore


def _measured(sim_id: str, model: str, created_at: str) -> SimEntry:
    return SimEntry(sim_id, "governance", sim_id, "p", "c", "pr", "ob", model, "when", created_at=created_at)


def test_el_modelo_de_referencia_es_el_de_la_config_o_el_de_la_ficha_mas_nueva(tmp_path: Path) -> None:
    """Un nombre fijo en el código envejece: con el modelo siguiente, todo salía candidato a retirarse."""
    store = SimStore(tmp_path / "sim.jsonl")
    assert store.reference_model() is None and store.retirement_candidates(store.reference_model()) == []
    store.append(_measured("S1", "new-model", "2026-12-10T00:00:00+00:00"))
    store.append(_measured("S2", "old-model", "2026-12-01T00:00:00+00:00"))
    assert store.reference_model() == "new-model" and store.reference_model("mine") == "mine"
    assert [e.id for e in store.retirement_candidates(store.reference_model())] == ["S2"]


def test_mando_usa_ese_modelo(tmp_path: Path, monkeypatch, capsys) -> None:
    from harness.__main__ import main
    from harness.observability import dashboard
    from harness.observability.doctor import DoctorReport

    monkeypatch.setattr(dashboard, "run_doctor", lambda paths: DoctorReport(ok=True, checks=()))
    monkeypatch.setenv("HARNESS_OVERLAY", "none")
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("HARNESS_MEMORY_ROOT", str(tmp_path / "mem"))
    assert main(["mando"]) == 0  # sin fichas ni config no hay modelo con el que comparar
    assert "(no reference model)" in capsys.readouterr().out
    SimStore(tmp_path / "mem" / "sim" / "entries.jsonl").append(_measured("S1", "some-model", "2026-12-10T00:00:00+00:00"))
    layer = tmp_path / "layer"
    layer.mkdir()
    for body, want in (("", "some-model"), ('[sim]\ncurrent_model = "mine"\n', "mine")):
        (layer / "overlay.toml").write_text(body, encoding="utf-8")
        monkeypatch.setenv("HARNESS_OVERLAY", str(layer))
        assert main(["mando"]) == 0
        assert f"({want})" in capsys.readouterr().out


def test_sim_store_append_load_and_retirement_candidates(tmp_path: Path) -> None:
    store = SimStore(tmp_path / "sim" / "entries.jsonl")
    assert store.load_all() == []

    e1 = SimEntry(
        id="SIM-001",
        layer="governance",
        component="heredoc_guard",
        problem="Acento grave en heredocs comillas simples daba 99% falsos positivos",
        change_summary="Solo validar escapes reales fuera de comillas simples",
        prediction="FP baja de 99% a <2%",
        observed_outcome="0 FP en 50 casos",
        model_version="claude-sonnet-4",
        retire_when="El modelo maneja escapes PowerShell sin errores en 30 tareas",
    )
    e2 = SimEntry(
        id="SIM-002",
        layer="context",
        component="agency_compactor",
        problem="Salidas largas de pytest saturan ventana",
        change_summary="Guardar crudo en caché y devolver resumen + ruta",
        prediction="Ahorra >=50% chars en logs grandes",
        observed_outcome="78% menos chars",
        model_version="gemini-4-neon",
        retire_when="Ventana nativa sin context rot",
    )
    store.append(e1)
    store.append(e2)

    loaded = store.load_all()
    assert [e.id for e in loaded] == ["SIM-001", "SIM-002"]
    assert store.get("SIM-001") == e1
    assert len(store.active_for("heredoc_guard")) == 1

    candidates = store.retirement_candidates(current_model="gemini-4-neon")
    assert [c.id for c in candidates] == ["SIM-001"]


def test_compact_tool_output_leaves_short_text_untouched(tmp_path: Path) -> None:
    res = compact_tool_output("salida corta\n", cache_dir=tmp_path, max_chars=500)
    assert res.compacted is False
    assert res.text == "salida corta\n"
    assert res.artifact_path is None
    assert res.saved_chars == 0


def test_compact_tool_output_persists_full_raw_and_returns_pointer(tmp_path: Path) -> None:
    lines = [f"linea-{i:03d}: resultado de prueba detallado" for i in range(120)]
    raw = "\n".join(lines)

    res = compact_tool_output(
        raw,
        cache_dir=tmp_path / "cache",
        label="pytest run",
        max_chars=800,
        head_lines=10,
        tail_lines=8,
    )
    assert res.compacted is True
    assert res.original_chars == len(raw)
    assert res.returned_chars < res.original_chars
    assert res.saved_chars > 0
    assert res.total_lines == 120
    assert res.artifact_path is not None
    assert res.artifact_path.is_file()
    assert res.artifact_path.read_text(encoding="utf-8") == raw
    assert "linea-000" in res.text
    assert "linea-119" in res.text
    assert "102 lines" in res.text
    assert str(res.artifact_path) in res.text
