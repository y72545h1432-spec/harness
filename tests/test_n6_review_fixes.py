"""N6, hallazgos de la revisión sustituta (ronda 10): ids con espacio, runtime sin session_id, OwnerStore roto,
fichero de vistos aunque no haya vetos, texto cambiado o veto reactivado, nombres reservados de Windows, escritura
atómica y el cableado del puente (excepción, DENY, PrePrompt)."""
from __future__ import annotations

import json
from pathlib import Path

from harness.governance.bridge import handle_runtime_event
from harness.governance.owner import OwnerStore, OwnerVeto, VetoReminder
from harness.governance.registry import GuardRegistry, GuardSpec
from harness.tools.events import DecisionKind, EventType, GuardDecision

SS, PP = EventType.SESSION_START, EventType.PRE_PROMPT


def _v1(vid: str, texto: str = "", activo: bool = True) -> dict:
    return {"id": vid, "text": texto or f"texto de {vid}", "pattern": None, "active": activo}


def _write(p: Path, data) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


def _rem(tmp_path: Path, buzon: list, owner_store=None) -> VetoReminder:
    return VetoReminder(tmp_path / "state", compiled_vetos_path=_write(tmp_path / "comp.json", []),
                        buzon_path=_write(tmp_path / "buzon.json", buzon), owner_store=owner_store)


def test_id_con_espacio_no_se_repite(tmp_path):
    r = _rem(tmp_path, [_v1("V 12")])
    assert "V 12" in r(SS, "s1")
    assert r(PP, "s1") == ""


def test_sin_session_id_se_muestran_siempre(tmp_path):
    r = _rem(tmp_path, [_v1("V906")])
    assert "V906" in r(PP, "") and "V906" in r(PP, "")


def test_nombre_reservado_de_windows_cuenta_como_invalido(tmp_path):
    r = _rem(tmp_path, [_v1("V906")])
    for sid in ("NUL", "con", "Com1", "lpt9.log"):
        assert "V906" in r(SS, sid) and "V906" in r(PP, sid)
    assert not (tmp_path / "state" / "vetos_seen").exists() or not any((tmp_path / "state" / "vetos_seen").iterdir())


class _BrokenStore:
    def active_vetos(self):
        raise ValueError("vetos.json roto")


def test_owner_store_roto_no_calla_las_otras_fuentes(tmp_path):
    r = _rem(tmp_path, [_v1("V906")], owner_store=_BrokenStore())
    assert "V906" in r(SS, "s1")


def test_owner_store_entra_en_la_lista(tmp_path):
    store = OwnerStore(tmp_path / "owner")
    store.add_veto(OwnerVeto(id="O1", text="veto del almacén"))
    assert "O1" in _rem(tmp_path, [], owner_store=store)(SS, "s1")


def test_sin_vetos_al_arrancar_el_primero_llega_como_decision_nueva(tmp_path):
    r = _rem(tmp_path, [])
    assert r(SS, "s1") == ""
    _write(tmp_path / "buzon.json", [_v1("V908")])
    txt = r(PP, "s1")
    assert "NEW RESTRICTION" in txt and "V908" in txt


def test_texto_cambiado_o_veto_reactivado_se_vuelve_a_avisar(tmp_path):
    r = _rem(tmp_path, [_v1("V906", "versión 1")])
    r(SS, "s1")
    _write(tmp_path / "buzon.json", [_v1("V906", "versión 2")])
    assert "versión 2" in r(PP, "s1")
    _write(tmp_path / "buzon.json", [_v1("V906", "versión 2", activo=False)])
    assert r(PP, "s1") == ""
    _write(tmp_path / "buzon.json", [_v1("V906", "versión 2")])
    assert "V906" in r(PP, "s1")


def test_vistos_se_escriben_atomicos_y_en_json(tmp_path):
    r = _rem(tmp_path, [_v1("V906")])
    r(SS, "s1")
    seen = tmp_path / "state" / "vetos_seen"
    assert isinstance(json.loads((seen / "s1.json").read_text(encoding="utf-8")), dict)
    assert not list(seen.glob("*.tmp"))


def _reg(event_type: EventType, kind: DecisionKind) -> GuardRegistry:
    reg = GuardRegistry()
    reg.register(GuardSpec(profiles=("general", "projects"), id="fake", sim_id="SIM-T", events=(event_type,),
                           fn=lambda ev: GuardDecision("fake", kind, "motivo"), fail_closed=False))
    return reg


def test_puente_recordatorio_que_lanza_no_tumba_el_hook(tmp_path):
    def boom(_e, _s):
        raise RuntimeError("x")
    payload = {"hook_event_name": "SessionStart", "session_id": "s1", "cwd": str(tmp_path)}
    code, _body = handle_runtime_event("claude-code", SS, payload, GuardRegistry(), veto_reminder=boom)
    assert code == 0


def test_puente_con_deny_no_llama_al_recordatorio(tmp_path):
    calls = []
    payload = {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "cwd": str(tmp_path), "prompt": "hola"}
    handle_runtime_event("claude-code", PP, payload, _reg(PP, DecisionKind.DENY),
                         veto_reminder=lambda e, s: calls.append(s) or "VETO")
    assert calls == []


def test_puente_inyecta_en_preprompt(tmp_path):
    r = _rem(tmp_path, [_v1("V906")])
    payload = {"hook_event_name": "UserPromptSubmit", "session_id": "agy-1", "cwd": str(tmp_path), "prompt": "hola"}
    code, body = handle_runtime_event("claude-code", PP, payload, GuardRegistry(), veto_reminder=r)
    assert code == 0 and "V906" in body["hookSpecificOutput"]["additionalContext"]


def test_texto_con_sustituto_suelto_no_calla_los_vetos(tmp_path):
    r = _rem(tmp_path, [])
    (tmp_path / "buzon.json").write_text(json.dumps([_v1("V906", "roto \ud83d aqui")]), encoding="utf-8")
    txt = r(SS, "s1")
    assert "V906" in txt
    txt.encode("utf-8")


def test_foto_ilegible_lista_todo_y_se_reescribe(tmp_path):
    r = _rem(tmp_path, [_v1("V906")])
    r(SS, "s1")
    (tmp_path / "state" / "vetos_seen" / "s1.json").write_text("{roto", encoding="utf-8")
    assert "V906" in r(PP, "s1")
    assert r(PP, "s1") == ""


def test_purga_barre_txt_viejos_y_tmp_huerfanos(tmp_path):
    import os
    import time
    r = _rem(tmp_path, [_v1("V906")])
    seen = tmp_path / "state" / "vetos_seen"
    seen.mkdir(parents=True)
    viejos = [seen / "antigua.txt", seen / ".s9.json.123.tmp"]
    t = time.time() - 8 * 86400
    for f in viejos:
        f.write_text("x", encoding="utf-8")
        os.utime(f, (t, t))
    r(SS, "s1")
    assert not any(f.exists() for f in viejos)
