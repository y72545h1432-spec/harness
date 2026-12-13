"""Pieza 1 del triaje: una sesion no interactiva (`claude -p` / SDK) ni lee ni escribe la continuidad."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.context import SessionContinuityStore
from harness.context.continuity import is_non_interactive_session
from harness.governance import build_default_registry, handle_runtime_event
from harness.tools.events import EventType


def _run(proj: Path, state: Path, cont, event, sid, extra=None):
    payload = {"cwd": str(proj), "session_id": sid}
    payload.update(extra or {})
    return handle_runtime_event("claude-code", event, payload, build_default_registry(
        repo_root=proj, state_root=state, enable_ola2_guards=True), continuity_store=cont)


def _scenario(tmp_path: Path):
    proj = tmp_path / "demo_demo"
    proj.mkdir()
    state = tmp_path / "state"
    return proj, state, SessionContinuityStore(state)


@pytest.mark.parametrize("val,expected", [
    ("sdk-cli", True), ("sdk-py", True), ("sdk-ts", True),
    ("cli", False), ("claude-desktop", False), ("", False), ("algo-nuevo", False),
])
def test_senal_del_entorno(val, expected):
    assert is_non_interactive_session({"CLAUDE_CODE_ENTRYPOINT": val}) is expected


def test_sin_senal_es_interactiva():
    assert is_non_interactive_session({}) is False


def test_no_interactiva_no_inyecta_ni_escribe(tmp_path, monkeypatch):
    proj, state, cont = _scenario(tmp_path)
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    _run(proj, state, cont, EventType.PRE_PROMPT, "s1", {"prompt": "Arreglar el filtro ffmpeg del mezclador"})
    _run(proj, state, cont, EventType.STOP, "s1")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "sdk-cli")
    code, resp = _run(proj, state, cont, EventType.SESSION_START, "s2")
    assert "continuity" not in str(resp).lower()
    size_before = sum(p.stat().st_size for p in state.rglob("*") if p.is_file() and "continuity" in str(p).lower())
    _run(proj, state, cont, EventType.PRE_PROMPT, "s2", {"prompt": "Arreglar el filtro ffmpeg del mezclador otra vez"})
    _run(proj, state, cont, EventType.STOP, "s2")
    size_after = sum(p.stat().st_size for p in state.rglob("*") if p.is_file() and "continuity" in str(p).lower())
    assert size_after == size_before
    assert "s2" not in "".join(p.read_text(encoding="utf-8", errors="ignore") for p in state.rglob("*")
                               if p.is_file() and "continuity" in str(p).lower())


def test_interactiva_sigue_igual(tmp_path, monkeypatch):
    proj, state, cont = _scenario(tmp_path)
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    _run(proj, state, cont, EventType.PRE_PROMPT, "s1", {"prompt": "Arreglar el filtro ffmpeg del mezclador"})
    _run(proj, state, cont, EventType.STOP, "s1")
    files = [p for p in state.rglob("*") if p.is_file() and "continuity" in str(p).lower()]
    assert files and "s1" in "".join(p.read_text(encoding="utf-8", errors="ignore") for p in files)
    code, resp = _run(proj, state, cont, EventType.SESSION_START, "s2")
    assert "ffmpeg" in str(resp)
