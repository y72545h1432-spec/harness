"""U3 (SPEC §0.5, §7.1 a2): `veto_guard` (SIM-005) falla cerrado y un patrón roto no calla.

- Si la guarda revienta, el registro deniega (antes `fail_closed=False` lo dejaba en WARN y pasaba).
- Un patrón que no compila no bloquea todo: avisa en cada evaluación que lo toca y el doctor se pone rojo.
"""
from __future__ import annotations

import json
from pathlib import Path

from harness.governance import guards as guards_mod
from harness.governance.guards import build_default_registry, make_veto_guard
from harness.observability.doctor import _check_veto_patterns_compile, run_doctor
from harness.tools.events import DecisionKind, EventType, HarnessEvent


def _ev(command: str) -> HarnessEvent:
    return HarnessEvent(event_type=EventType.PRE_TOOL, runtime="claude-code", cwd="",
                        tool_name="Bash", tool_input={"command": command})


def _compiled(tmp_path: Path, entries: list[dict]) -> Path:
    p = tmp_path / "vetos.json"
    p.write_text(json.dumps(entries), encoding="utf-8")
    return p


def test_veto_guard_registrada_falla_cerrado(tmp_path, monkeypatch):
    compiled_dir = tmp_path / "compiled"
    compiled_dir.mkdir()
    (compiled_dir / "vetos.json").write_text("[]", encoding="utf-8")
    reg = build_default_registry(compiled_policy_dir=compiled_dir, owner_vetos_path=tmp_path / "no-existe.json")
    spec = next(s for s in reg.list_guards() if s.id == "veto_guard")
    assert spec.fail_closed is True

    def boom(*a, **k):
        raise RuntimeError("haystack roto")

    _compiled(compiled_dir, [{"id": "DEC-X", "text": "t", "pattern": "nada", "match_scope": "all"}])
    monkeypatch.setattr(guards_mod, "_veto_haystack", boom)
    report = reg.evaluate(_ev("ls"))
    veto = next(d for d in report.decisions if d.guard_id == "veto_guard")
    assert veto.decision is DecisionKind.DENY
    assert report.final_decision is DecisionKind.DENY


def test_patron_roto_avisa_con_su_id_y_no_bloquea(tmp_path):
    path = _compiled(tmp_path, [{"id": "DEC-ROTO", "text": "roto", "pattern": "(sin-cerrar", "match_scope": "all"}])
    guard = make_veto_guard(compiled_vetos_path=path)
    dec = guard(_ev("git status"))
    assert dec.decision is DecisionKind.WARN
    assert "DEC-ROTO" in dec.reason and "broken pattern" in dec.reason and "not being applied" in dec.reason


def test_patron_roto_no_tapa_otro_veto_que_si_casa(tmp_path):
    path = _compiled(tmp_path, [
        {"id": "DEC-ROTO", "text": "roto", "pattern": "(sin-cerrar", "match_scope": "all"},
        {"id": "DEC-OK", "text": "prohibido borrar", "pattern": r"\brm\s+-rf\b", "match_scope": "all"},
    ])
    dec = make_veto_guard(compiled_vetos_path=path)(_ev("rm -rf build"))
    assert dec.decision is DecisionKind.DENY and "DEC-OK" in dec.reason


def test_doctor_rojo_nombra_el_veto_compilado_roto(tmp_path):
    path = _compiled(tmp_path, [
        {"id": "DEC-ROTO", "pattern": "(sin-cerrar", "active": True},
        {"id": "DEC-INACTIVO", "pattern": "[", "active": False},
        {"id": "DEC-OK", "pattern": "bien"},
    ])
    res = _check_veto_patterns_compile(path, tmp_path / "owner")
    assert res.ok is False and "DEC-ROTO" in res.detail and "DEC-INACTIVO" not in res.detail


def test_doctor_rojo_nombra_el_veto_de_owner_store_roto(tmp_path):
    owner = tmp_path / "owner"
    owner.mkdir()
    (owner / "vetos.json").write_text(json.dumps([
        {"id": "OWN-ROTO", "text": "x", "pattern": "a{2,1}", "active": True},
    ]), encoding="utf-8")
    res = _check_veto_patterns_compile(tmp_path / "no-existe.json", owner)
    assert res.ok is False and "OWN-ROTO" in res.detail


def test_doctor_verde_sin_patrones_rotos(tmp_path):
    path = _compiled(tmp_path, [{"id": "DEC-OK", "pattern": "bien"}])
    assert _check_veto_patterns_compile(path, tmp_path / "owner").ok is True


def test_run_doctor_incluye_el_chequeo():
    # Tarea 13 (C8): es opcional; corre cuando la capa lo declara en `doctor.extra_checks`.
    names = {c.name for c in run_doctor(extra_checks=("veto_patterns_compile",)).checks}
    assert "veto_patterns_compile" in names
