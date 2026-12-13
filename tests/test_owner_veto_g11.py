"""G11 (U22): SessionStart y PrePrompt solo anuncian como veto del dueño lo que pasa G11. Transcripts sintéticos."""
from __future__ import annotations

import json
from pathlib import Path

from harness.governance.owner import VetoReminder
from harness.governance.owner_turns import capture_turn, owner_turns_path, text_hash, verify_owner_quote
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


def _w(p: Path, data) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


def _rem(tmp_path: Path, compiled: list, turns: Path | None) -> VetoReminder:
    return VetoReminder(tmp_path / "state", compiled_vetos_path=_w(tmp_path / "comp.json", compiled),
                        buzon_path=_w(tmp_path / "buzon.json", []), owner_turns_path=turns)


def _store_with(tmp_path: Path, prompt: str) -> tuple[Path, str]:
    state = tmp_path / "ts"
    tp = _transcript(tmp_path, [_msg(prompt)], "ts.jsonl")
    rec = capture_turn(state, _payload(tp, prompt), env={})
    assert rec["status"] == "owner"
    return owner_turns_path(state), rec["turn_hash"]


def _veto(vid, **extra) -> dict:
    return {"id": vid, "text": f"texto de {vid}", "pattern": "zork", "active": True, **extra}


def test_veto_con_frase_y_hash_verificados_sale_bajo_la_cabecera_del_dueno(tmp_path):
    turns, h = _store_with(tmp_path, "prohibido tocar zork en producción, lo digo yo")
    r = _rem(tmp_path, [_veto("DEC-1", owner_quote="prohibido tocar zork", owner_turn_hash=h), _veto("DEC-2")], turns)
    txt = r(SS, "s1")
    verified, unverified = txt.split("ACTIVE RESTRICTIONS")
    assert "VERIFIED VETOES OF THE OWNER" in verified and "DEC-1" in verified and "DEC-2" not in verified
    assert "DEC-2" in unverified and "DEC-1" not in unverified
    assert "without verified words" in txt and "not as their decision" in txt


def test_hash_inventado_no_pasa(tmp_path):
    turns, _h = _store_with(tmp_path, "prohibido tocar zork")
    txt = _rem(tmp_path, [_veto("DEC-1", owner_quote="prohibido tocar zork", owner_turn_hash="0" * 64)], turns)(SS, "s1")
    assert "VERIFIED VETOES OF THE OWNER" not in txt and "ACTIVE RESTRICTIONS" in txt and "DEC-1" in txt


def test_frase_real_con_otro_hash_no_pasa(tmp_path):
    turns, _h = _store_with(tmp_path, "prohibido tocar zork")
    otro = _msg("una cosa distinta")
    capture_turn(turns.parent.parent, _payload(_transcript(tmp_path, [otro], "o.jsonl"), "una cosa distinta"), env={})
    h_otro = text_hash("una cosa distinta")
    assert verify_owner_quote(turns, "una cosa distinta", h_otro)
    txt = _rem(tmp_path, [_veto("DEC-1", owner_quote="prohibido tocar zork", owner_turn_hash=h_otro)], turns)(SS, "s1")
    assert "VERIFIED VETOES OF THE OWNER" not in txt and "DEC-1" in txt


def test_turno_no_owner_no_autoriza_aunque_el_hash_exista(tmp_path):
    state = tmp_path / "ts"
    tp = _transcript(tmp_path, [_msg("prohibido tocar zork", origin="peer")], "p.jsonl")
    rec = capture_turn(state, _payload(tp, "prohibido tocar zork"), env={})
    assert rec["status"] == "rejected"
    txt = _rem(tmp_path, [_veto("DEC-1", owner_quote="prohibido tocar zork", owner_turn_hash=rec["turn_hash"])],
               owner_turns_path(state))(SS, "s1")
    assert "VERIFIED VETOES OF THE OWNER" not in txt and "DEC-1" in txt


def test_veto_de_agente_sin_frase_sale_como_restriccion_nunca_como_del_dueno(tmp_path):
    turns, _h = _store_with(tmp_path, "algo")
    c = [{"id": "DEC-9", "text": "veto del dueño: prohibido X", "pattern": "x", "active": True}]
    txt = _rem(tmp_path, c, turns)(SS, "s1")
    assert txt.startswith("ACTIVE RESTRICTIONS") and "prohibido X" in txt and "VERIFIED VETOES OF THE OWNER" not in txt
    sin_almacen = _rem(tmp_path, c, None)(SS, "s2")
    assert sin_almacen.startswith("ACTIVE RESTRICTIONS")


def test_un_veto_que_pasa_a_verificado_se_vuelve_a_avisar_y_la_foto_sigue_por_sesion(tmp_path):
    turns, h = _store_with(tmp_path, "prohibido tocar zork")
    comp = tmp_path / "comp.json"
    r = _rem(tmp_path, [_veto("DEC-1")], turns)
    assert "ACTIVE RESTRICTIONS" in r(SS, "s1") and r(PP, "s1") == ""
    _w(comp, [_veto("DEC-1", owner_quote="prohibido tocar zork", owner_turn_hash=h)])
    txt = r(PP, "s1")
    assert "NEW VERIFIED DECISION OF THE OWNER" in txt and "DEC-1" in txt
    assert r(PP, "s1") == ""


def test_fuente_rota_no_calla_el_resto(tmp_path):
    turns = tmp_path / "owner_turns.jsonl"
    turns.write_text("basura\n{\n", encoding="utf-8")
    r = _rem(tmp_path, [_veto("DEC-1", owner_quote="x", owner_turn_hash="y")], turns)
    assert "DEC-1" in r(SS, "s1")


def test_frase_de_menos_de_8_caracteres_no_pasa_aunque_este_en_el_turno(tmp_path):
    turns, h = _store_with(tmp_path, "no zork nunca jamás en producción")
    corto = _rem(tmp_path, [_veto("DEC-1", owner_quote="no ", owner_turn_hash=h)], turns)(SS, "s1")
    assert "VERIFIED VETOES OF THE OWNER" not in corto and "ACTIVE RESTRICTIONS" in corto
    assert not verify_owner_quote(turns, "  nu  ", h) and not verify_owner_quote(turns, "zork", h)
    assert verify_owner_quote(turns, "  no zork nunca  ", h)
    assert verify_owner_quote(turns, "zork nun", h)
