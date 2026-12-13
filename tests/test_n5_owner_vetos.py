"""N5 (ronda 8-9): una sola fuente de vetos.

v1 lee `buzon/vetos.json` en vivo; v2 leía solo el compilado. Ahora `veto_guard` lee también el buzón: un veto
activo con patrón que aún no está compilado niega en el acto, con la semántica de v1 (alcance «todo»). Si un veto
compilado lo nombra con `legacy_id`, gana el compilado y su `match_scope` (así V003 no vuelve a dar falsos
positivos en documentos). `harness doctor` avisa de los vetos del buzón sin compilar."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.execution.config import ConfigError
from harness.governance.guards import build_default_registry, make_veto_guard
from harness.governance.owner import VetoReminder, owner_veto_fields
from harness.observability.doctor import _check_owner_vetos_compiled
from harness.tools.events import DecisionKind, EventType, HarnessEvent



def _ev(tool: str, **ti) -> HarnessEvent:
    return HarnessEvent(event_type=EventType.PRE_TOOL, runtime="claude-code", tool_name=tool, tool_input=ti)


def _buzon(tmp_path: Path, *vetos: dict) -> Path:
    p = tmp_path / "vetos.json"
    p.write_text(json.dumps(list(vetos), ensure_ascii=False), encoding="utf-8")
    return p


def _v1(vid: str, patron: str | None, activo: bool = True) -> dict:
    return {"id": vid, "text": f"veto de prueba {vid}", "pattern": patron, "active": activo}


def _compiled(tmp_path: Path, *vetos: dict) -> Path:
    p = tmp_path / "compiled_vetos.json"
    p.write_text(json.dumps(list(vetos)), encoding="utf-8")
    return p


def test_veto_del_buzon_sin_compilar_niega_en_el_acto(tmp_path):
    g = make_veto_guard(owner_vetos_path=_buzon(tmp_path, _v1("V900", r"\bzork\s+run\b")))
    d = g(_ev("Bash", command="zork run --all"))
    assert d.decision is DecisionKind.DENY
    assert "V900" in d.reason and "not compiled" in d.reason
    assert g(_ev("Write", file_path="C:/x/notas.md", content="hoy: zork run")).decision is DecisionKind.DENY


def test_veto_inactivo_o_sin_patron_no_niega(tmp_path):
    g = make_veto_guard(owner_vetos_path=_buzon(tmp_path, _v1("V901", r"zork", activo=False), _v1("V902", None)))
    assert g(_ev("Bash", command="zork run")).decision is DecisionKind.ALLOW


def test_buzon_roto_o_ausente_no_rompe(tmp_path):
    roto = tmp_path / "vetos.json"
    roto.write_text("{no es json", encoding="utf-8")
    assert make_veto_guard(owner_vetos_path=roto)(_ev("Bash", command="ls")).decision is DecisionKind.ALLOW
    falta = tmp_path / "no_existe.json"
    assert make_veto_guard(owner_vetos_path=falta)(_ev("Bash", command="ls")).decision is DecisionKind.ALLOW


def test_patron_que_no_compila_descarta_solo_ese_veto(tmp_path):
    g = make_veto_guard(owner_vetos_path=_buzon(tmp_path, _v1("V903", r"(roto"), _v1("V904", r"zork")))
    d = g(_ev("Bash", command="zork"))
    assert d.decision is DecisionKind.DENY and "V904" in d.reason


def test_legacy_id_compilado_gana_y_conserva_su_alcance(tmp_path):
    buzon = _buzon(tmp_path, _v1("V905", r"\bzork\s+run\b"))
    comp = _compiled(tmp_path, {"id": "DEC-900", "text": "zork retirado", "pattern": r"\bzork\s+run\b",
                                "match_scope": "config", "legacy_id": "V905", "active": True})
    g = make_veto_guard(compiled_vetos_path=comp, owner_vetos_path=buzon)
    assert g(_ev("Write", file_path="C:/x/notas.md", content="la orden zork run ya no se usa")).decision \
        is DecisionKind.ALLOW
    d = g(_ev("Bash", command="zork run"))
    assert d.decision is DecisionKind.DENY and "DEC-900" in d.reason and "V905" not in d.reason


def test_multiedit_y_notebook_tambien_se_miran(tmp_path):
    g = make_veto_guard(owner_vetos_path=_buzon(tmp_path, _v1("V906", r"zork")))
    me = _ev("MultiEdit", file_path="C:/x/a.py", edits=[{"old_string": "a", "new_string": "zork()"}])
    assert g(me).decision is DecisionKind.DENY
    nb = _ev("NotebookEdit", notebook_path="C:/x/a.ipynb", new_source="zork()")
    assert g(nb).decision is DecisionKind.DENY


def test_multiedit_en_config_tambien_se_mira(tmp_path):
    comp = _compiled(tmp_path, {"id": "DEC-901", "text": "t", "pattern": "zork", "match_scope": "config",
                                "active": True})
    g = make_veto_guard(compiled_vetos_path=comp)
    me = _ev("MultiEdit", file_path="C:/x/conf.toml", edits=[{"old_string": "a", "new_string": "zork = 1"}])
    assert g(me).decision is DecisionKind.DENY


def test_registro_conecta_el_buzon(tmp_path):
    reg = build_default_registry(owner_vetos_path=_buzon(tmp_path, _v1("V907", r"zork")))
    rep = reg.evaluate(_ev("Bash", command="zork"))
    assert rep.final_decision is DecisionKind.DENY


def test_doctor_avisa_de_vetos_sin_compilar(tmp_path):
    buzon = _buzon(tmp_path, _v1("V908", r"zork"), _v1("V909", r"otro"), _v1("V910", None))
    comp = _compiled(tmp_path, {"id": "DEC-902", "pattern": "otro", "legacy_id": "V909", "active": True})
    r = _check_owner_vetos_compiled(buzon, comp)
    assert not r.ok and "V908" in r.detail and "V909" not in r.detail and "V910" not in r.detail
    comp2 = _compiled(tmp_path, {"id": "DEC-902", "pattern": "otro", "legacy_id": "V909", "active": True},
                      {"id": "DEC-903", "pattern": "zork", "legacy_id": "V908", "active": True})
    assert _check_owner_vetos_compiled(buzon, comp2).ok
    assert _check_owner_vetos_compiled(tmp_path / "no_existe.json", comp2).ok


NAMES = {"text": "lema", "pattern": "busca", "active": "vale"}


def test_la_capa_dice_como_llama_su_fichero_a_cada_campo(tmp_path):
    path = _buzon(tmp_path, {"id": "V911", "lema": "nada de zork", "busca": "zork", "vale": True},
                  {"id": "V912", "lema": "x", "busca": "otro", "vale": False})
    d = make_veto_guard(owner_vetos_path=path, owner_veto_fields=NAMES)(_ev("Bash", command="zork otro"))
    assert d.decision is DecisionKind.DENY and "nada de zork" in d.reason
    reg = build_default_registry(owner_vetos_path=path, owner_veto_fields=NAMES)
    assert reg.evaluate(_ev("Bash", command="zork")).final_decision is DecisionKind.DENY
    assert reg.evaluate(_ev("Bash", command="otro")).final_decision is DecisionKind.ALLOW
    reminder = VetoReminder(tmp_path / "state", buzon_path=path, veto_fields=NAMES)
    assert reminder.active() == [("V911", "nada de zork")]


def test_el_doctor_ve_un_fichero_con_otros_nombres_de_campo(tmp_path):
    path = _buzon(tmp_path, {"id": "V911", "lema": "nada de zork", "busca": "zork", "vale": True})
    comp = _compiled(tmp_path, {"id": "DEC-904", "pattern": "zork", "legacy_id": "V911", "active": True})
    assert _check_owner_vetos_compiled(path, comp, NAMES).ok
    r = _check_owner_vetos_compiled(path, comp)
    assert not r.ok and "veto_fields" in r.detail


def test_el_doctor_nombra_lo_que_no_se_puede_leer(tmp_path):
    """Una entrada con otros nombres de campo, o sin `id`, no se aplica: callarlo sería perder un veto."""
    old = {"id": "V913", "lema": "nada de zork", "busca": "zork"}
    r = _check_owner_vetos_compiled(_buzon(tmp_path, _v1("V914", None), old), _compiled(tmp_path))
    assert not r.ok and "V913" in r.detail and "V914" not in r.detail
    for entry in ({"text": "sin id", "pattern": "zork"}, "zork"):
        r = _check_owner_vetos_compiled(_buzon(tmp_path, entry), _compiled(tmp_path))
        assert not r.ok and "entry 1" in r.detail, entry


def test_el_recordatorio_no_inventa_un_veto_sin_texto(tmp_path):
    old = {"id": "V913", "lema": "nada de zork", "busca": "zork", "vale": True}
    path = _buzon(tmp_path, old, {**old, "id": "V915", "vale": False}, {"id": "V916", "pattern": "x", "reviewed": False})
    rows = dict(VetoReminder(tmp_path / "state", buzon_path=path).active())
    assert set(rows) == {"V913", "V916"}  # el V915 está marcado como inactivo, se llame como se llame el campo
    assert all("cannot be read" in text and "harness doctor" in text for text in rows.values())
    assert make_veto_guard(owner_vetos_path=path)(_ev("Bash", command="x")).decision is DecisionKind.DENY


def test_el_motivo_de_un_veto_sin_compilar_manda_a_harness_decide(tmp_path):
    reason = make_veto_guard(owner_vetos_path=_buzon(tmp_path, _v1("V900", "zork")))(_ev("Bash", command="zork")).reason
    assert "harness decide set" in reason and "decisions.json" not in reason


def test_los_nombres_salen_de_la_capa(tmp_path, monkeypatch):
    (tmp_path / "overlay.toml").write_text('[owner]\nvetos = "v.json"\nveto_fields = {text = "lema"}\n', encoding="utf-8")
    monkeypatch.setenv("HARNESS_OVERLAY", str(tmp_path))
    assert owner_veto_fields() == {"text": "lema"}
    for bad in ('{title = "lema"}', '{text = ""}', '"lema"'):
        (tmp_path / "overlay.toml").write_text(f"[owner]\nveto_fields = {bad}\n", encoding="utf-8")
        with pytest.raises(ConfigError, match="owner.veto_fields"):
            owner_veto_fields()


def test_un_veto_retirado_ya_no_se_compila(toy_compiled):
    vetos = json.loads((toy_compiled / "vetos.json").read_text(encoding="utf-8"))
    assert [v.get("legacy_id") for v in vetos] == ["V901"]
