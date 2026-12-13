"""U11 / §7.9 (i): el recuerdo automático de `harness-memory` en cada prompt está apagado por defecto.

Fichas de un agente, sin procedencia, entraban hasta 4 por prompt por coincidencia de palabras (también con
«dame la hora»). Se reenciende solo si D6 lo justifica.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

from harness.__main__ import main as cli_main
from harness.context import MemoryFact, MemoryStore
from harness.governance import bridge
from harness.governance.bridge import handle_runtime_event
from harness.governance.registry import GuardRegistry
from harness.tools.events import EventType


def _store(tmp_path: Path) -> MemoryStore:
    mem = MemoryStore(tmp_path / "memory" / "facts")
    mem.save(MemoryFact(id="demo-ffmpeg", title="Demo usa ffmpeg local sin nube", domain="demo",
                        body="El procesamiento de audio y video se ejecuta localmente con ffmpeg.",
                        tags=("demo", "ffmpeg")))
    return mem


def test_constante_apagada():
    assert bridge.MEMORY_AUTO_RECALL is False


def test_prompt_que_antes_traia_fichas_no_inyecta_nada(tmp_path):
    code, resp = handle_runtime_event("claude-code", EventType.PRE_PROMPT,
                                      {"prompt": "como procesa video demo con ffmpeg"}, GuardRegistry(),
                                      memory_store=_store(tmp_path))
    assert code == 0
    assert "[memory]" not in json.dumps(resp, ensure_ascii=False)
    assert "demo-ffmpeg" not in json.dumps(resp, ensure_ascii=False)


def test_hook_real_no_inyecta_fichas(tmp_path, monkeypatch, capsys):
    mem_root = tmp_path / "hm"
    MemoryStore(mem_root / "facts").save(MemoryFact(
        id="ficha-hora", title="Dame la hora del reloj", domain="x", body="la hora del reloj", tags=("hora",)))
    monkeypatch.setenv("HARNESS_MEMORY_ROOT", str(mem_root))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(
        {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "cwd": str(tmp_path), "prompt": "dame la hora"})))
    assert cli_main(["hook", "claude-code", "UserPromptSubmit"]) == 0
    out = capsys.readouterr().out
    assert "ficha-hora" not in out and "[memory]" not in out
