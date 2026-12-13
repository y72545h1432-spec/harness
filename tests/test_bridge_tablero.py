"""Tablero derivado en el puente: SessionStart inyecta el brief y Stop/SessionEnd registran el cierre.

Las dos piezas entran por argumentos (`tablero_brief`, `cierre_registrar`) y se sustituyen aquí por falsos: ninguna
prueba lee la foto ni escribe `cierres.jsonl`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.execution.checkpoint import CheckpointStore, SessionCheckpoint, resolve_project_branch
from harness.governance import bridge
from harness.governance.bridge import handle_runtime_event
from harness.governance.registry import GuardRegistry, GuardSpec
from harness.tools.events import DecisionKind, EventType, GuardDecision

BRIEF = "[board app · snapshot 14:32 (4 min ago)]\n- red · claude/y · PR #31 checks failing"


class _Brief:
    def __init__(self, texto: str = BRIEF, error: bool = False) -> None:
        self.texto, self.error, self.llamadas = texto, error, []

    def __call__(self, cwd: str, session_id: str) -> str:
        self.llamadas.append((cwd, session_id))
        if self.error:
            raise RuntimeError("foto rota")
        return self.texto


class _Registrar:
    def __init__(self, error: bool = False) -> None:
        self.error, self.llamadas = error, []

    def __call__(self, cwd: str, session_id: str, payload: dict) -> bool:
        self.llamadas.append((cwd, session_id, payload))
        if self.error:
            raise OSError("disco lleno")
        return True


@pytest.fixture(autouse=True)
def _interactiva(monkeypatch):
    monkeypatch.setattr(bridge, "is_non_interactive_session", lambda: False)


def _reg(kind: DecisionKind | None = None, event: EventType = EventType.SESSION_START) -> GuardRegistry:
    reg = GuardRegistry()
    if kind is not None:
        reg.register(GuardSpec(id="fake", sim_id="SIM-T", events=(event,),
                               fn=lambda ev: GuardDecision("fake", kind, "motivo de prueba"), fail_closed=False,
                               profiles=("general", "projects")))
    return reg


def _texto(resp: dict) -> str:
    return str((resp.get("hookSpecificOutput") or {}).get("additionalContext") or "")


def _run(event: EventType, cwd: str, *, reg: GuardRegistry | None = None, **kw):
    payload = {"cwd": cwd, "session_id": "s1", "last_assistant_message": "Siguiente: abrir el PR"}
    return handle_runtime_event("claude-code", event, payload, reg or _reg(), **kw), payload


def test_session_start_inyecta_el_brief(tmp_path):
    b = _Brief()
    (code, resp), _ = _run(EventType.SESSION_START, str(tmp_path), tablero_brief=b)
    assert code == 0
    assert BRIEF in _texto(resp)
    assert b.llamadas == [(str(tmp_path), "s1")]


def _checkpoint(tmp_path: Path) -> CheckpointStore:
    store = CheckpointStore(tmp_path / "state")
    proj, branch = resolve_project_branch(str(tmp_path))
    store.save(SessionCheckpoint(project=proj, branch=branch, session_id="s0", summary="resumen viejo",
                                 next_step="paso viejo"))
    return store


def test_con_brief_no_inyecta_el_handoff(tmp_path):
    (code, resp), _ = _run(EventType.SESSION_START, str(tmp_path), tablero_brief=_Brief(),
                           checkpoint_store=_checkpoint(tmp_path))
    texto = _texto(resp)
    assert BRIEF in texto and "[handoff" not in texto


def test_sin_brief_si_inyecta_el_handoff(tmp_path):
    (code, resp), _ = _run(EventType.SESSION_START, str(tmp_path), tablero_brief=_Brief(""),
                           checkpoint_store=_checkpoint(tmp_path))
    assert "[handoff" in _texto(resp)


@pytest.mark.parametrize("event", [EventType.STOP, EventType.SESSION_END])
def test_stop_y_session_end_registran_el_cierre(tmp_path, event):
    r = _Registrar()
    (code, resp), payload = _run(event, str(tmp_path), cierre_registrar=r)
    assert code == 0
    assert r.llamadas == [(str(tmp_path), "s1", payload)]


@pytest.mark.parametrize("event", [EventType.PRE_PROMPT, EventType.POST_TOOL, EventType.PRE_COMPACT])
def test_otros_eventos_no_llaman_a_ninguno(tmp_path, event):
    b, r = _Brief(), _Registrar()
    _run(event, str(tmp_path), tablero_brief=b, cierre_registrar=r)
    assert b.llamadas == [] and r.llamadas == []


def test_session_start_no_registra_y_stop_no_pide_brief(tmp_path):
    b, r = _Brief(), _Registrar()
    _run(EventType.SESSION_START, str(tmp_path), tablero_brief=b, cierre_registrar=r)
    assert r.llamadas == []
    _run(EventType.STOP, str(tmp_path), tablero_brief=b, cierre_registrar=r)
    assert len(b.llamadas) == 1 and len(r.llamadas) == 1


@pytest.mark.parametrize("event,kind", [
    (EventType.SESSION_START, None), (EventType.SESSION_START, DecisionKind.WARN),
    (EventType.STOP, None), (EventType.SESSION_END, DecisionKind.WARN),
])
def test_una_pieza_que_falla_no_cambia_la_respuesta(tmp_path, event, kind):
    (base, _p) = _run(event, str(tmp_path), reg=_reg(kind, event))
    (con, _p) = _run(event, str(tmp_path), reg=_reg(kind, event), tablero_brief=_Brief(error=True),
                     cierre_registrar=_Registrar(error=True))
    assert con == base


def test_no_interactiva_no_llama_a_ninguno(tmp_path, monkeypatch):
    monkeypatch.setattr(bridge, "is_non_interactive_session", lambda: True)
    b, r = _Brief(), _Registrar()
    (code, resp), _ = _run(EventType.SESSION_START, str(tmp_path), tablero_brief=b, cierre_registrar=r)
    _run(EventType.STOP, str(tmp_path), tablero_brief=b, cierre_registrar=r)
    assert b.llamadas == [] and r.llamadas == []
    assert "[board" not in _texto(resp)


@pytest.mark.parametrize("event", [EventType.SESSION_START, EventType.STOP, EventType.SESSION_END])
def test_deny_no_llama_a_ninguno(tmp_path, event):
    b, r = _Brief(), _Registrar()
    (code, resp), _ = _run(event, str(tmp_path), reg=_reg(DecisionKind.DENY, event), tablero_brief=b,
                           cierre_registrar=r)
    assert b.llamadas == [] and r.llamadas == []


@pytest.mark.parametrize("event", [EventType.SESSION_START, EventType.STOP, EventType.SESSION_END])
def test_cwd_vacio_no_llama_a_ninguno(event):
    b, r = _Brief(), _Registrar()
    _run(event, "   ", tablero_brief=b, cierre_registrar=r)
    assert b.llamadas == [] and r.llamadas == []
