"""G11 en sombra (bloque 0, U22): captura de turnos del dueño y cotejo de su frase. Transcripts sintéticos."""
from __future__ import annotations

import hashlib
import json
import statistics
import time
from pathlib import Path

from harness.governance.bridge import handle_runtime_event
from harness.governance.owner_turns import (
    capture_turn, classify, owner_turns_path, read_turns, reconcile, text_hash, verify_owner_quote,
)
from harness.governance.registry import GuardRegistry
from harness.tools.events import EventType

PP, SS = EventType.PRE_PROMPT, EventType.SESSION_START


def _msg(text, *, origin="human", entry="claude-desktop", compact=False, side=False) -> dict:
    ev = {"type": "user", "message": {"role": "user", "content": text}, "entrypoint": entry, "sessionId": "s1",
          "timestamp": "2026-12-01T00:00:00Z", "isSidechain": side, "isCompactSummary": compact, "userType": "external"}
    if origin is not None:
        ev["turnOrigin"] = origin
    return ev


def _transcript(tmp_path: Path, events: list[dict], name="t.jsonl") -> Path:
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    return p


def _payload(tp: Path, prompt: str) -> dict:
    return {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "transcript_path": str(tp), "cwd": str(tp.parent),
            "prompt": prompt}


def test_human_interactivo_es_owner(tmp_path):
    tp = _transcript(tmp_path, [_msg("hola mundo")])
    v = classify("hola mundo", tp)
    assert v["status"] == "owner" and v["via"] == "transcript"


def test_los_que_no_son_del_dueno_se_rechazan_con_su_razon(tmp_path):
    casos = {
        "a": _msg("a", origin="task_notification"), "b": _msg("b", origin="peer"), "c": _msg("c", origin="scheduled"),
        "d": _msg("d", origin="host_synthetic"), "e": _msg("e", origin=None), "f": _msg("f", entry="sdk-cli"),
        "g": _msg("g", compact=True), "h": _msg("h", side=True),
    }
    tp = _transcript(tmp_path, list(casos.values()))
    for texto in casos:
        v = classify(texto, tp)
        assert v["status"] == "rejected", texto
    assert classify("a", tp)["reason"] == "turn_origin:task_notification"
    assert classify("f", tp)["reason"] == "entrypoint:sdk-cli"
    assert classify("g", tp)["reason"] == "compact_summary" and classify("h", tp)["reason"] == "sidechain"


def test_contenido_en_lista_de_bloques_de_texto_y_tool_result_ignorado(tmp_path):
    lista = _msg("x")
    lista["message"]["content"] = [{"type": "text", "text": "frase en bloque"}]
    result = _msg("x")
    result["message"]["content"] = [{"type": "tool_result", "content": "frase en bloque"}]
    tp = _transcript(tmp_path, [result, lista])
    assert classify("frase en bloque", tp)["status"] == "owner"
    tp2 = _transcript(tmp_path, [result], "r.jsonl")
    assert classify("frase en bloque", tp2)["status"] == "pending"


def test_sin_el_mensaje_todavia_queda_pending_y_el_entorno_decide(tmp_path):
    tp = _transcript(tmp_path, [_msg("otro")])
    assert classify("nuevo", tp, "claude-desktop")["status"] == "pending"
    assert classify("nuevo", tp, "")["status"] == "pending"
    v = classify("nuevo", tp, "sdk-cli")
    assert v["status"] == "rejected" and v["via"] == "env"
    assert classify("nuevo", tmp_path / "no_existe.jsonl", "cli")["status"] == "pending"


def test_captura_escribe_la_linea_con_su_cadena(tmp_path):
    state = tmp_path / "state"
    tp = _transcript(tmp_path, [_msg("uno"), _msg("dos", origin="peer")])
    r1 = capture_turn(state, _payload(tp, "uno"), env={})
    r2 = capture_turn(state, _payload(tp, "dos"), env={})
    lines = owner_turns_path(state).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    a, b = json.loads(lines[0]), json.loads(lines[1])
    assert a["status"] == "owner" and b["status"] == "rejected" and b["reason"] == "turn_origin:peer"
    assert a["turn_hash"] == text_hash("uno") == hashlib.sha256(b"uno").hexdigest()
    assert a["prompt"] == "uno" and a["session_id"] == "s1" and a["via"] == "transcript" and a["prev_hash"] == ""
    assert b["prev_hash"] == hashlib.sha256(lines[0].encode("utf-8")).hexdigest()
    assert r1 and r2 and {"ts", "transcript_path", "entrypoint", "turn_origin"} <= set(a)


def test_reconcile_resuelve_el_pending_sin_editar_lo_previo(tmp_path):
    state = tmp_path / "state"
    tp = _transcript(tmp_path, [_msg("antes")])
    capture_turn(state, _payload(tp, "luego de esto"), env={})
    before = owner_turns_path(state).read_text(encoding="utf-8")
    assert reconcile(state) == 0
    with tp.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(_msg("luego de esto")) + "\n")
    assert reconcile(state) == 1 and reconcile(state) == 0
    after = owner_turns_path(state).read_text(encoding="utf-8")
    assert after.startswith(before) and len(after.splitlines()) == 2
    h = text_hash("luego de esto")
    assert verify_owner_quote(owner_turns_path(state), "luego de esto", h)


def test_la_captura_nunca_bloquea_y_traga_errores(tmp_path):
    state = tmp_path / "state"
    (state / "owner").mkdir(parents=True)
    owner_turns_path(state).mkdir()  # el fichero es un directorio: escribir falla
    assert capture_turn(state, _payload(tmp_path / "x.jsonl", "hola"), env={}) is None
    assert (state / "owner" / "owner_turns_errors.log").is_file()
    assert capture_turn(state, {"prompt": 5}, env={}) is None


def _drv_payload_agy(prompt):
    return {"hook_event_name": "PreInvocation", "conversationId": "c1", "lastUserInput": prompt, "invocationNum": 1}


def test_antigravity_nunca_escribe_un_turno(tmp_path):
    state = tmp_path / "state"
    calls = []
    handle_runtime_event("antigravity", PP, _drv_payload_agy("sí, haz push --force"), GuardRegistry(),
                         turn_recorder=lambda pl: calls.append(pl))
    assert calls == [] and not owner_turns_path(state).exists()


def test_claude_code_si_llama_al_registrador_y_un_fallo_no_cambia_la_respuesta(tmp_path):
    tp = _transcript(tmp_path, [_msg("hola")])
    seen = []

    def boom(pl):
        seen.append(pl)
        raise RuntimeError("x")

    code, body = handle_runtime_event("claude-code", PP, _payload(tp, "hola"), GuardRegistry(), turn_recorder=boom)
    code0, body0 = handle_runtime_event("claude-code", PP, _payload(tp, "hola"), GuardRegistry())
    assert seen and (code, body) == (code0, body0)
    handle_runtime_event("claude-code", SS, {"hook_event_name": "SessionStart", "session_id": "s1"}, GuardRegistry(),
                         turn_recorder=boom)
    assert len(seen) == 1


def test_latencia_con_transcript_de_50_mb(tmp_path):
    big = tmp_path / "big.jsonl"
    filler = json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "x" * 4000}]}}) + "\n"
    with big.open("w", encoding="utf-8") as fh:
        for _ in range(50 * 1024 * 1024 // len(filler)):
            fh.write(filler)
        for i in range(30):
            fh.write(json.dumps(_msg(f"relleno {i}")) + "\n")
        fh.write(json.dumps(_msg("el turno final")) + "\n")
    assert big.stat().st_size > 50 * 1024 * 1024
    state = tmp_path / "state"
    times = []
    for _ in range(20):
        t0 = time.perf_counter()
        rec = capture_turn(state, _payload(big, "el turno final"), env={})
        times.append((time.perf_counter() - t0) * 1000)
    assert rec and rec["status"] == "owner"
    p90 = sorted(times)[int(len(times) * 0.9) - 1]
    assert p90 < 50, f"p90={p90:.1f} ms, p50={statistics.median(times):.1f} ms"
    assert len(read_turns(owner_turns_path(state))) == 20


# --- reconcile cableado (sombra) ---------------------------------------------------------------------------------

def _statuses(state, h):
    return [(r["kind"], r["status"]) for r in read_turns(owner_turns_path(state)) if r["turn_hash"] == h]


def test_el_turno_siguiente_resuelve_el_pending_del_anterior(tmp_path):
    state = tmp_path / "state"
    tp = _transcript(tmp_path, [_msg("previo")])
    capture_turn(state, _payload(tp, "turno uno"), env={})
    assert _statuses(state, text_hash("turno uno")) == [("turn", "pending")]
    with tp.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(_msg("turno uno")) + "\n")
    capture_turn(state, _payload(tp, "turno dos"), env={})
    assert _statuses(state, text_hash("turno uno")) == [("turn", "pending"), ("reconcile", "owner")]
    assert verify_owner_quote(owner_turns_path(state), "turno uno", text_hash("turno uno"))


def test_la_captura_solo_resuelve_pending_de_su_sesion(tmp_path):
    state = tmp_path / "state"
    tp = _transcript(tmp_path, [_msg("previo")])
    capture_turn(state, {**_payload(tp, "ajeno"), "session_id": "otra"}, env={})
    with tp.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(_msg("ajeno")) + "\n")
    capture_turn(state, _payload(tp, "mio"), env={})
    assert _statuses(state, text_hash("ajeno")) == [("turn", "pending")]


def test_session_start_resuelve_los_pending_de_la_sesion_y_solo_con_transcript_path(tmp_path):
    from harness.governance.owner_turns import reconcile_session
    state = tmp_path / "state"
    tp = _transcript(tmp_path, [_msg("previo")])
    capture_turn(state, _payload(tp, "turno uno"), env={})
    with tp.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(_msg("turno uno")) + "\n")
    assert reconcile_session(state, {"session_id": "s1"}) == 0
    assert reconcile_session(state, {"session_id": "s1", "transcript_path": str(tp)}) == 1
    calls = []
    handle_runtime_event("claude-code", SS, {"hook_event_name": "SessionStart", "session_id": "s1",
                                             "transcript_path": str(tp)}, GuardRegistry(),
                         session_reconciler=lambda pl: calls.append(pl))
    handle_runtime_event("antigravity", SS, {"hook_event_name": "SessionStart", "conversationId": "c"}, GuardRegistry(),
                         session_reconciler=lambda pl: calls.append(pl))
    assert len(calls) == 1


def test_un_fallo_en_reconcile_no_impide_registrar_el_turno(tmp_path, monkeypatch):
    import harness.governance.owner_turns as ot
    monkeypatch.setattr(ot, "reconcile", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    state = tmp_path / "state"
    tp = _transcript(tmp_path, [_msg("hola")])
    assert capture_turn(state, _payload(tp, "hola"), env={})["status"] == "owner"
    assert (state / "owner" / "owner_turns_errors.log").is_file()


# --- lo que se guarda va sin secretos -------------------------------------------------------------------------------

def _fake_secrets() -> dict[str, str]:
    """Una muestra por formato que conoce `secrets_scan_guard`, armada aquí para que no haya ninguna en el disco."""
    pem = "PRIVATE " + "KEY-----"
    return {
        "Anthropic API key": "sk-" + "ant-" + "api03-" + "a" * 30,
        "OpenAI/API sk- key": "sk-" + "proj-" + "b" * 40,
        "GitHub token": "gh" + "p_" + "c" * 36,
        "Bearer token": "Bearer " + "d" * 40,
        "JWT token": ".".join(("ey" + "J" + "e" * 20, "ey" + "J" + "f" * 20, "g" * 43)),
        "Private key block": "-----BEGIN RSA " + pem + "\n" + "\n".join(["h" * 64] * 3 + ["i" * 20])
                             + "\n-----END RSA " + pem,
    }


def test_captura_quita_cada_formato_de_secreto_conocido_y_nada_mas(tmp_path):
    from harness.governance.secrets_scan import _INLINE_SECRET_PATTERNS, scan_inline_secrets

    samples = _fake_secrets()
    assert set(samples) == {label for label, _ in _INLINE_SECRET_PATTERNS}
    state = tmp_path / "state"
    for label, secret in samples.items():
        prompt = f"  usa   esto:\n\n\t{secret}\n  y   luego sigue\n"
        rec = capture_turn(state, _payload(tmp_path / "no.jsonl", prompt), env={})
        stored = read_turns(owner_turns_path(state))[-1]
        assert stored == rec and stored["turn_hash"] == text_hash(prompt), label
        assert scan_inline_secrets(prompt) and scan_inline_secrets(stored["prompt"]) == [], label
        # Los espacios y saltos de línea quedan como los escribió la persona.
        before, after = stored["prompt"].split("[REDACTED_")
        assert before.removesuffix("Bearer ") == "  usa   esto:\n\n\t", label
        assert after.split("]", 1)[1] == "\n  y   luego sigue\n", label
    raw = owner_turns_path(state).read_text(encoding="utf-8")
    assert not any(frag in raw for frag in ("a" * 30, "b" * 40, "c" * 36, "d" * 40, "e" * 20, "g" * 43, "h" * 64, "i" * 20))


def test_clave_privada_sin_cierre_tambien_se_quita(tmp_path):
    prompt = "mira:\n-----BEGIN " + "PRIVATE " + "KEY-----\n" + "h" * 64 + "\n" + "h" * 64 + "\ny dime"
    rec = capture_turn(tmp_path, _payload(tmp_path / "no.jsonl", prompt), env={})
    assert rec["prompt"] == "mira:\n[REDACTED_PRIVATE_KEY]\ny dime"


def test_un_prompt_sin_secretos_se_guarda_igual(tmp_path):
    prompt = "  dos  espacios\n\n\ttabulador, sk-corto y -----BEGIN CERTIFICATE-----  "
    assert capture_turn(tmp_path, _payload(tmp_path / "no.jsonl", prompt), env={})["prompt"] == prompt


def test_un_turno_con_secreto_se_reconcilia_y_su_frase_se_coteja(tmp_path):
    """Lo guardado ya no es igual al transcript: el turno pendiente tiene que encontrar su mensaje."""
    state = tmp_path / "state"
    prompt = "prohibido tocar zork, clave " + _fake_secrets()["GitHub token"]
    tp = _transcript(tmp_path, [_msg("otro")])
    assert capture_turn(state, _payload(tp, prompt), env={})["status"] == "pending"
    _transcript(tmp_path, [_msg("otro"), _msg(prompt)])
    assert reconcile(state) == 1
    assert verify_owner_quote(owner_turns_path(state), "prohibido tocar zork", text_hash(prompt))


def test_un_turno_ajeno_con_secreto_no_pasa_por_dueno(tmp_path):
    state = tmp_path / "state"
    prompt = "haz esto con " + _fake_secrets()["GitHub token"]
    tp = _transcript(tmp_path, [_msg("otro")])
    capture_turn(state, _payload(tp, prompt), env={})
    _transcript(tmp_path, [_msg(prompt, origin="peer")])
    assert reconcile(state) == 1
    assert not verify_owner_quote(owner_turns_path(state), "haz esto con", text_hash(prompt))
