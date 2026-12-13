"""Tarea 20, ronda 1 (13): los informes cuentan el `ask`.

El informe semanal da una columna `ask` por guarda; la detección automática de FP sospechosos mira los `ask` como los
`deny` (un `ask` sobre algo legítimo es un disparo de más) y un `ask` posterior no cuenta como «la misma acción salió
bien»."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

from harness.observability import report_weekly as rw
from harness.verification import fp_measure as fm


def _ts(day: str) -> str:
    return datetime.fromisoformat(day + "T12:00:00").replace(tzinfo=timezone.utc).isoformat()


def test_el_informe_semanal_cuenta_ask(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    ts = _ts("2026-11-25")
    rows = [{"ts": ts, "guard_id": "harness_self_guard", "decision": d, "ms": 1.0} for d in ("ask", "ask", "allow")]
    (logs / "guard_decisions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    g = rw.guard_figures(tmp_path, date(2026, 11, 23), date(2026, 11, 29))["guard_p90_and_blocks"]["value"]
    assert g["harness_self_guard"]["ask"] == 2
    assert g["harness_self_guard"]["deny"] == 0


def _row(decision: str, did: str, t: float) -> dict:
    return {"session_id": "s1", "t": t, "event": "PreTool", "decision": decision, "decision_id": did,
            "tool_name": "Bash", "target_hash": "h1"}


def test_un_ask_seguido_de_la_misma_accion_permitida_es_sospechoso():
    turns = {"s1": [{"t": 1005.0, "prompt": "intenta otra vez"}]}
    got = fm.detect_suspects([_row("ask", "a", 1000.0), _row("allow", "b", 1010.0)], turns)
    assert got == [{"decision_id": "a", "source": "auto:same_action_allowed"}]


def test_un_ask_posterior_no_es_la_accion_permitida():
    turns = {"s1": [{"t": 1005.0, "prompt": "intenta otra vez"}]}
    assert fm.detect_suspects([_row("deny", "a", 1000.0), _row("ask", "b", 1010.0)], turns) == []
