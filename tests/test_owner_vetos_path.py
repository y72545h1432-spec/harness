"""Tarea 7: `owner_vetos_path` sale de la config; el informe semanal y el núcleo no fijan rutas del dueño."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from harness.governance.owner import owner_vetos_path
from harness.observability import report_weekly as rw

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def home(monkeypatch, tmp_path: Path) -> Path:
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.delenv("HARNESS_OVERLAY", raising=False)
    monkeypatch.delenv("HARNESS_OWNER_VETOS", raising=False)
    return h


def _overlay(base: Path, body: str) -> Path:
    d = base / "ov"
    d.mkdir(parents=True, exist_ok=True)
    (d / "overlay.toml").write_text(body, encoding="utf-8")
    return d


def test_con_variable_gana(home, monkeypatch, tmp_path):
    monkeypatch.setenv("HARNESS_OWNER_VETOS", str(tmp_path / "v.json"))
    assert owner_vetos_path() == tmp_path / "v.json"


def test_con_capa_usa_owner_vetos(home, monkeypatch, tmp_path):
    ov = _overlay(tmp_path, '[owner]\nvetos = "~/buzon/vetos.json"\n')
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    assert owner_vetos_path() == home / "buzon" / "vetos.json"


def test_sin_nada_no_hay_vetos_y_no_falla(home):
    assert owner_vetos_path() is None


def test_capa_sin_vetos_da_none(home, monkeypatch, tmp_path):
    monkeypatch.setenv("HARNESS_OVERLAY", str(_overlay(tmp_path, "")))
    assert owner_vetos_path() is None


def _build(tmp_path, **kw):
    return rw.build_report(weeks=1, until=date(2026, 11, 29), projects_dir=tmp_path / "p",
                           state_root=tmp_path / "state", **kw)


def test_informe_sin_capa_usa_code_root_y_sin_buzon(home):
    repos, buzon = rw.configured_sources()
    assert repos == [str(ROOT)] and buzon is None
    rep = _build(home.parent, repos=[], buzon=None)
    fig = rep["weeks"][0]["figures"]["owner_interruptions"]
    assert fig["value"] is None and "no [report] buzon" in fig["why"]


def test_informe_con_capa_usa_repos_y_buzon_de_la_capa(home, monkeypatch, tmp_path):
    ov = _overlay(tmp_path, '[report]\nrepos = ["~/a", "~/b"]\nbuzon = "~/bz.md"\n')
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    repos, buzon = rw.configured_sources()
    assert repos == [str(home / "a"), str(home / "b")]
    assert buzon == str(home / "bz.md")


@pytest.mark.parametrize("rel", ["governance/owner.py", "observability/report_weekly.py"])
def test_sin_rutas_del_dueno_en_el_nucleo(rel):
    text = (ROOT / "harness" / rel).read_text(encoding="utf-8")
    assert 'r"C:\\Users' not in text
