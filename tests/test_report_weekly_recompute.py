"""C6: el informe semanal publica la receta (`recompute`) de las cifras que salen de un jsonl; `report verify` las recalcula."""

from __future__ import annotations

import copy
import json
from datetime import date, datetime
from pathlib import Path

from harness.__main__ import _cmd_report_verify
from harness.observability import report_weekly as rw
from harness.observability.report_verify import verify_report_detail

REPO = Path(__file__).resolve().parents[1]
WEEK = date(2026, 11, 25)


def _ts(day: str, hh: int = 12) -> str:
    return datetime.fromisoformat(f"{day}T{hh:02d}:00:00").astimezone().isoformat()


def _report(tmp_path: Path) -> dict:
    state = tmp_path / "state"
    (state / "logs").mkdir(parents=True)
    rows = [
        {"ts": _ts("2026-11-24"), "guard_id": "g1", "decision": "deny", "ms": 2.0},
        {"ts": _ts("2026-11-25"), "guard_id": "g1", "decision": "allow", "ms": 4.0},
        {"ts": _ts("2026-11-26"), "guard_id": "g2", "decision": "deny", "ms": 10.0},
        {"ts": _ts("2026-11-27"), "guard_id": "g2", "decision": "warn", "ms": 6.0},
        {"ts": _ts("2026-10-01"), "guard_id": "g9", "decision": "deny", "ms": 999.0},  # fuera de la semana
    ]
    (state / "logs" / "guard_decisions.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    projects = tmp_path / "projects"
    projects.mkdir()
    return rw.build_report(weeks=1, until=WEEK, projects_dir=projects, state_root=state, repos=[],
                           buzon=str(tmp_path / "no-buzon.md"))


def test_las_cifras_de_guardas_traen_receta_y_se_recalculan(tmp_path):
    rep = _report(tmp_path)
    figs = rep["weeks"][0]["figures"]
    for key in ("guard_evaluations", "guard_denies", "guard_p90_ms"):
        assert figs[key]["recompute"]["file"], key
    assert figs["guard_evaluations"]["value"] == 4 and figs["guard_denies"]["value"] == 2
    res = verify_report_detail(rep, code_root=REPO)
    assert res.fails == []
    assert {"2026-W48/guard_evaluations", "2026-W48/guard_denies", "2026-W48/guard_p90_ms"} <= set(res.recalculated)


def test_la_fuente_es_la_carpeta_de_estado_que_se_leyo(tmp_path, monkeypatch):
    """El informe de otro `state_root` no cita los registros vivos de la máquina."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "sin_arnes"))
    assert verify_report_detail(_report(tmp_path), code_root=REPO).fails == []


def test_toda_cifra_sin_receta_dice_por_que(tmp_path):
    rep = _report(tmp_path)
    res = verify_report_detail(rep, code_root=REPO)
    figs = rep["weeks"][0]["figures"]
    assert res.not_recalculable, "el caso debe incluir al menos una cifra compuesta"
    for tag in res.not_recalculable:
        assert figs[tag.split("/", 1)[1]].get("no_recompute"), tag


def test_falsear_una_cifra_da_rc_1(tmp_path, capsys):
    rep = _report(tmp_path)
    ok = tmp_path / "ok.json"
    ok.write_text(json.dumps(rep), encoding="utf-8")
    assert _cmd_report_verify(str(ok)) == 0
    bad = copy.deepcopy(rep)
    bad["weeks"][0]["figures"]["guard_denies"]["value"] = 3
    badp = tmp_path / "bad.json"
    badp.write_text(json.dumps(bad), encoding="utf-8")
    assert _cmd_report_verify(str(badp)) == 1
    assert "guard_denies" in capsys.readouterr().out
