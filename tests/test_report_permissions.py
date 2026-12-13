"""Pieza 2 del triaje: «ventanas de permiso» del informe semanal, con transcripts sinteticos."""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path

import pytest

from harness.observability import report_transcripts as rt
from harness.observability import report_weekly as rw


def _row(typ, ts, **kw):
    ts = datetime.fromisoformat(ts).astimezone().isoformat()  # la hora de la máquina, sea la que sea
    return {"type": typ, "timestamp": ts, "sessionId": "s1", "cwd": "C:/Users/you/harness", **kw}


def _use(tid, ts):
    return _row("assistant", ts, uuid="u" + tid, message={"id": "m" + tid, "model": "claude-sonnet-5-5", "content": [
        {"type": "tool_use", "id": tid, "name": "Bash", "input": {"command": "rm -rf SECRETO_NO_DEBE_SALIR"}}],
        "usage": {"input_tokens": 1, "output_tokens": 1, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}})


def _res(tid, ts, pd):
    return _row("user", ts, toolUseResult={"stdout": "ok"}, permissionDecision=pd,
                message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": "x"}]})


def _make(tmp_path: Path) -> Path:
    # miercoles 2026-11-25 (semana W48), en la hora de la máquina.
    rows = [
        _use("a", "2026-11-25T12:00:00"),
        _res("a", "2026-11-25T12:00:10", {"decision": "accept", "source": "user_temporary"}),   # 10 s, de dia
        _use("b", "2026-11-25T13:00:00"),
        _res("b", "2026-11-25T13:10:00", {"decision": "reject", "source": "user_reject"}),      # 600 s, rechazado
        _use("c", "2026-11-25T14:00:00"),
        _res("c", "2026-11-25T14:00:01", {"decision": "accept", "source": "user_temporary"}),   # 1 s: no es persona
        _use("d", "2026-11-25T14:30:00"),
        _res("d", "2026-11-25T14:30:00", {"decision": "reject", "source": "config"}),           # rechazo automatico
        _use("e", "2026-11-25T14:40:00"),
        _res("e", "2026-11-25T14:40:02", {"decision": "accept", "source": "config"}),           # regla allow: no es aviso
    ]
    p = tmp_path / "projects" / "C--p" / "s1.jsonl"
    p.parent.mkdir(parents=True)
    p.write_text("\n".join(json.dumps(r, separators=(",", ":")) for r in rows) + "\n", encoding="utf-8")
    return tmp_path / "projects"


def _report(tmp_path):
    return rw.build_report(weeks=1, until=date(2026, 11, 29), projects_dir=_make(tmp_path),
                           state_root=tmp_path / "state", repos=[], buzon=str(tmp_path / "no_buzon.md"))


def test_cifras_exactas_de_dos_pedidos(tmp_path):
    f = _report(tmp_path)["weeks"][0]["figures"]
    w = f["permission_windows_per_day"]
    assert w["value"] == {"2026-11-25": 2}
    assert w["n"] == 2 and w["formula"] and w["source"]
    wait = f["permission_wait_seconds"]
    assert wait["value"] == 610.0 and wait["n"] == 2
    assert wait["max_s"] == 600.0 and wait["formula"] and wait["source"]
    assert f["permission_auto_rejects"]["value"] == 1
    assert f["permission_windows_night"]["value"] == 0
    assert f["permission_windows_night"]["n"] == 2
    assert f["permission_instant_resolved"]["value"] == 1


def test_de_noche_y_sin_texto(tmp_path):
    rows = [_use("n", "2026-11-25T23:30:00"),
            _res("n", "2026-11-25T23:35:00", {"decision": "accept", "source": "user_permanent"})]
    p = tmp_path / "projects" / "C--p" / "s1.jsonl"
    p.parent.mkdir(parents=True)
    p.write_text("\n".join(json.dumps(r, separators=(",", ":")) for r in rows) + "\n", encoding="utf-8")
    rep = rw.build_report(weeks=1, until=date(2026, 11, 29), projects_dir=tmp_path / "projects",
                          state_root=tmp_path / "state", repos=[], buzon=str(tmp_path / "x.md"))
    f = rep["weeks"][0]["figures"]
    assert f["permission_windows_night"]["value"] == 1
    assert f["permission_wait_seconds"]["value"] == 300.0
    blob = json.dumps(rep) + "".join(q.read_text(encoding="utf-8") for q in (tmp_path / "state").rglob("*.json"))
    assert "SECRETO_NO_DEBE_SALIR" not in blob


def test_sin_pedidos_es_null_con_why(tmp_path):
    proj = tmp_path / "projects" / "C--p"
    proj.mkdir(parents=True)
    (proj / "s1.jsonl").write_text(json.dumps(_use("a", "2026-11-25T12:00:00")) + "\n", encoding="utf-8")
    rep = rw.build_report(weeks=1, until=date(2026, 11, 29), projects_dir=tmp_path / "projects",
                          state_root=tmp_path / "state", repos=[], buzon=str(tmp_path / "x.md"))
    w = rep["weeks"][0]["figures"]["permission_windows_per_day"]
    assert w["value"] is None and w["why"]


@pytest.mark.parametrize("hour, night", [(21, 0), (22, 1), (6, 1), (7, 0)])
def test_la_noche_es_la_de_la_maquina(tmp_path, hour, night):
    """De 22 a 7 h donde está quien lo corre: una zona fija llamaba noche a la mañana de otro país."""
    proj = tmp_path / "projects" / "C--p"
    proj.mkdir(parents=True)
    rows = [_use("n", f"2026-11-25T{hour:02d}:00:00"),
            _res("n", f"2026-11-25T{hour:02d}:05:00", {"decision": "accept", "source": "user_temporary"})]
    (proj / "s1.jsonl").write_text("\n".join(json.dumps(r, separators=(",", ":")) for r in rows) + "\n", encoding="utf-8")
    rep = rw.build_report(weeks=1, until=date(2026, 11, 29), projects_dir=tmp_path / "projects",
                          state_root=tmp_path / "state", repos=[], buzon=None)
    fig = rep["weeks"][0]["figures"]["permission_windows_night"]
    assert fig["value"] == night and "UTC-5" not in fig["formula"]


def test_el_informe_no_fija_una_zona_horaria():
    """La máquina que corre las pruebas puede estar justo en la zona que alguien deje fija."""
    for module in (rw, rt):
        assert not re.search(r"\b(?:timezone|ZoneInfo)\(", Path(module.__file__).read_text(encoding="utf-8"))
