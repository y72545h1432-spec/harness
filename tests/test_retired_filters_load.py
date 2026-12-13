"""El filtro de retirados lee la política compilada de verdad (auditoría del 2 dic: quedaba vacío)."""

from __future__ import annotations

import json

from harness.__main__ import _load_retired_filters
from harness.__main__ import main as cli_main


def test_real_compiled_policy_yields_retired_names_and_ghost_tokens(toy_compiled):
    domains, tokens = _load_retired_filters(toy_compiled)
    assert domains == ["toyproj", "toysvc"]  # `service.alive` sigue activo y no entra
    assert tokens == ["toy service", "toyproj", "toysvc"]


def test_old_and_new_keys_are_both_read(tmp_path):
    comp = tmp_path / "compiled"
    comp.mkdir(parents=True)
    (comp / "catalog_filters.json").write_text(
        json.dumps({
            "retired_domains": ["viejo"],
            "retired_tokens": ["tok-viejo"],
            "retired_projects": ["p1"],
            "retired_services": ["s1"],
            "retired_topics": [{"topic_key": "service.s1", "ghost_tokens": ["fantasma s1", ""]}],
        }),
        encoding="utf-8",
    )
    domains, tokens = _load_retired_filters(comp)
    assert domains == ["p1", "s1", "viejo"]
    assert tokens == ["fantasma s1", "tok-viejo"]


def test_missing_file_gives_empty(tmp_path):
    assert _load_retired_filters(tmp_path) == ([], [])


def test_sweep_sin_nada_compilado_lo_dice_y_sale_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HARNESS_OVERLAY", "none")
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    assert cli_main(["policy", "sweep", "--target", str(tmp_path)]) == 2
    out = capsys.readouterr()
    assert "policy compile" in out.err and out.out == ""


def test_sweep_de_una_ruta_que_no_existe_no_dice_cero_fantasmas(tmp_path, monkeypatch, capsys, seed_compiled):
    """La base no retira nada: sin nombres que buscar, una ruta mal escrita salía como «0 fantasmas»."""
    monkeypatch.setenv("HARNESS_OVERLAY", "none")
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    seed_compiled(tmp_path / "state" / "compiled")
    assert cli_main(["policy", "sweep", "--target", str(tmp_path / "no_existe")]) == 2
    out = capsys.readouterr()
    assert "no_existe" in out.err and out.out == ""
    assert cli_main(["policy", "sweep", "--target", str(tmp_path)]) == 0
