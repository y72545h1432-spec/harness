"""T7 de la Ola 4.3: latencia de cada petición a la API sacada de los transcripts (sin OTel ni proceso residente).

Cada petición deja una línea `api-request` (id, hora de salida); sus bloques de respuesta llegan como líneas
`assistant` con `requestRef` = ese id. Primer bloque − salida ≈ espera hasta la primera respuesta; último − salida
= duración total. Con los tokens de salida da la velocidad.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from harness.observability.report_transcripts import merge_day, parse_transcript

T0 = datetime(2026, 12, 4, 15, 0, 0, tzinfo=timezone.utc)


def _iso(sec: float) -> str:
    return (T0 + timedelta(seconds=sec)).isoformat().replace("+00:00", "Z")


def _asst(ref: str, sec: float, out_tok: int, think_ms=None, mid="msg_1") -> dict:
    d = {"type": "assistant", "requestRef": ref, "timestamp": _iso(sec), "sessionId": "s", "cwd": "C:\\x",
         "message": {"id": mid, "model": "claude-opus-5-5", "content": [{"type": "text", "text": "secreto"}],
                     "usage": {"input_tokens": 1, "cache_read_input_tokens": 10, "output_tokens": out_tok}}}
    if think_ms is not None:
        d["thinkingDurationMs"] = think_ms
    return d


def test_latencia_por_peticion_desde_api_request_hasta_el_ultimo_bloque(tmp_path):
    lines = [
        {"type": "api-request", "id": "req_a", "timestamp": _iso(0)},
        _asst("req_a", 2.0, 300, think_ms=1500),
        _asst("req_a", 5.0, 300),
        {"type": "api-request", "id": "req_b", "timestamp": _iso(10)},
        _asst("req_b", 11.0, 50, mid="msg_2"),
        _asst("req_zzz", 12.0, 5, mid="msg_3"),  # sin su api-request: no cuenta
    ]
    p = tmp_path / "t.jsonl"
    # compacto, como los transcripts reales: el lector filtra por '"type":"…"' sin espacios antes de parsear
    p.write_text("\n".join(json.dumps(x, separators=(",", ":")) for x in lines) + "\n", encoding="utf-8")
    days = parse_transcript(p, sidechain_file=False)
    api = merge_day(list(days.values()))["api"]
    assert sorted(api) == sorted([["claude-opus-5-5", 2.0, 5.0, 300, 1500], ["claude-opus-5-5", 1.0, 1.0, 50, 0]])
    assert "secreto" not in json.dumps(days)


def test_el_informe_semanal_da_p50_p90_de_latencia_y_velocidad_por_modelo():
    from harness.observability.report_weekly import api_latency_figure

    day = {"api": [["claude-opus-5-5", 1.0, 3.0, 200, 0], ["claude-opus-5-5", 2.0, 6.0, 400, 500],
                   ["claude-sonnet-5-5", 0.5, 1.5, 100, 0], ["claude-sonnet-5-5", 0.0, 0.0, 0, 0]]}
    fig = api_latency_figure([day, {}])
    v = fig["value"]
    assert fig["n"] == 4
    opus = v["claude-opus-5-5"]
    assert opus["peticiones"] == 2 and opus["primera_respuesta_s_p50"] == 1.5 and opus["total_s_p90"] is not None
    assert opus["tokens_salida_por_s_p50"] == 100.0  # 200/(3-1) y 400/(6-2): los dos dan 100
    assert v["claude-sonnet-5-5"]["peticiones"] == 2  # la de 0 s cuenta en tiempos, no en velocidad


def test_sin_peticiones_el_informe_lo_dice_y_no_inventa_cifras():
    from harness.observability.report_weekly import api_latency_figure

    assert api_latency_figure([{"api": []}])["value"] is None
