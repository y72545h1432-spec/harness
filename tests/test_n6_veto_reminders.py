"""N6 (ronda 9-10): recordatorio de vetos al arrancar y en sesión viva, que hacía `veto_hook` y no corría en ningún
canal. `SessionStart` lista los vetos activos (también los blandos, sin patrón) y apunta los vistos; `PrePrompt`
muestra solo los que la sesión no ha visto. Un runtime sin `SessionStart` (Antigravity) los ve en el primer turno.
Incluye la nota de la ronda 9 sobre `doctor` y el hash de la política, que no depende de los finales de línea."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from harness.governance.bridge import handle_runtime_event
from harness.governance.owner import VetoReminder, load_owner_vetos
from harness.governance.policy import _sha256_file
from harness.governance.registry import GuardRegistry
from harness.observability.doctor import _check_owner_vetos_compiled
from harness.tools.events import EventType

SS, PP = EventType.SESSION_START, EventType.PRE_PROMPT


def _v1(vid: str, patron: str | None, activo: bool = True) -> dict:
    return {"id": vid, "text": f"texto de {vid}", "pattern": patron, "active": activo}


def _write(p: Path, data) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


def _rem(tmp_path: Path, buzon: list, compiled: list | None = None) -> VetoReminder:
    return VetoReminder(tmp_path / "state", compiled_vetos_path=_write(tmp_path / "comp.json", compiled or []),
                        buzon_path=_write(tmp_path / "buzon.json", buzon))


def test_arranque_lista_duros_y_blandos_sin_duplicar_el_compilado(tmp_path):
    r = _rem(tmp_path, [_v1("V905", "zork"), _v1("V906", None), _v1("V907", "x", activo=False)],
             [{"id": "DEC-900", "text": "zork retirado", "pattern": "zork", "legacy_id": "V905", "active": True}])
    txt = r(SS, "s1")
    assert "DEC-900" in txt and "zork retirado" in txt and "V906" in txt
    assert "V905" not in txt and "V907" not in txt


def test_tras_el_arranque_el_primer_prompt_no_repite(tmp_path):
    r = _rem(tmp_path, [_v1("V906", None)])
    assert r(SS, "s1")
    assert r(PP, "s1") == ""


def test_veto_nuevo_en_sesion_viva_se_avisa_una_vez(tmp_path):
    r = _rem(tmp_path, [_v1("V906", None)])
    r(SS, "s1")
    _write(tmp_path / "buzon.json", [_v1("V906", None), _v1("V908", "zork")])
    txt = r(PP, "s1")
    assert "NEW RESTRICTION" in txt and "V908" in txt and "V906" not in txt
    assert r(PP, "s1") == ""


def test_runtime_sin_arranque_los_ve_en_el_primer_turno(tmp_path):
    r = _rem(tmp_path, [_v1("V906", None)])
    txt = r(PP, "agy-1")
    assert "ACTIVE RESTRICTIONS" in txt and "VERIFIED VETOES OF THE OWNER" not in txt and "V906" in txt
    assert r(PP, "agy-1") == ""


def test_sin_vetos_activos_no_dice_nada(tmp_path):
    r = _rem(tmp_path, [_v1("V907", "x", activo=False)])
    assert r(SS, "s1") == "" and r(PP, "s1") == ""


def test_session_id_invalido_no_escribe_fuera(tmp_path):
    r = _rem(tmp_path, [_v1("V906", None)])
    assert "V906" in r(SS, "../fuera")
    assert "V906" in r(PP, "../fuera")
    assert not (tmp_path / "fuera.json").exists()
    assert not any((tmp_path / "state").rglob("*.json"))


def test_arranque_purga_vistos_de_mas_de_7_dias(tmp_path):
    r = _rem(tmp_path, [_v1("V906", None)])
    seen = tmp_path / "state" / "vetos_seen"
    old, recent = _write(seen / "vieja.json", {}), _write(seen / "reciente.json", {})
    t = time.time() - 8 * 86400
    os.utime(old, (t, t))
    r(SS, "s1")
    assert not old.exists() and recent.exists() and (seen / "s1.json").exists()


def test_load_owner_vetos_con_y_sin_patron(tmp_path):
    p = _write(tmp_path / "b.json", [_v1("V1", "a"), _v1("V2", None), _v1("V3", "b", activo=False)])
    assert [v["id"] for v in load_owner_vetos(p)] == ["V1"]
    assert [v["id"] for v in load_owner_vetos(p, require_pattern=False)] == ["V1", "V2"]
    assert load_owner_vetos(_write(tmp_path / "n.json", None)) == []


def test_el_puente_inyecta_el_recordatorio_en_el_arranque(tmp_path):
    r = _rem(tmp_path, [_v1("V906", None)])
    payload = {"hook_event_name": "SessionStart", "session_id": "s1", "cwd": str(tmp_path)}
    code, body = handle_runtime_event("claude-code", SS, payload, GuardRegistry(), veto_reminder=r)
    assert code == 0 and "V906" in body["hookSpecificOutput"]["additionalContext"]


def test_doctor_buzon_que_no_es_lista_o_patron_roto(tmp_path):
    comp = _write(tmp_path / "comp.json", [])
    for data in (None, 123, {}):
        res = _check_owner_vetos_compiled(_write(tmp_path / "b.json", data), comp)
        assert not res.ok and "not a list" in res.detail
    res = _check_owner_vetos_compiled(_write(tmp_path / "b.json", [_v1("V909", "(roto")]), comp)
    assert not res.ok and "V909" in res.detail and "does not compile" in res.detail


def test_hash_de_la_politica_no_depende_de_los_finales_de_linea(tmp_path):
    lf, crlf = tmp_path / "lf.json", tmp_path / "crlf.json"
    lf.write_bytes(b'{\n  "a": 1\n}\n')
    crlf.write_bytes(b'{\r\n  "a": 1\r\n}\r\n')
    assert _sha256_file(lf) == _sha256_file(crlf)
