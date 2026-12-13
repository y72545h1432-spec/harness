"""Pruebas de auto-recall acotado (<=150 tokens) y CLI memory/dream."""

from __future__ import annotations

import json
import sys
from io import StringIO
from pathlib import Path

from harness.__main__ import main as cli_main
from harness.context import (
    DreamProposal,
    DreamStagingStore,
    MemoryFact,
    MemoryStore,
    format_recall_snippet,
)
from harness.governance.bridge import handle_runtime_event
from harness.governance.registry import GuardRegistry
from harness.tools.events import EventType


def test_format_recall_snippet_respects_token_budget() -> None:
    facts = [
        (
            MemoryFact(
                id=f"f-{i}",
                title=f"Decision tecnica {i} sobre arquitectura modular",
                domain="demo",
                body="Detalle extenso " * 12,
                tags=("demo",),
            ),
            2.0 - i * 0.1,
        )
        for i in range(6)
    ]
    snippet = format_recall_snippet(facts, max_tokens=150)
    assert snippet.startswith("[memory]")
    assert len(snippet) <= 150 * 4


def test_bridge_pre_prompt_injects_recall_snippet(tmp_path: Path) -> None:
    mem = MemoryStore(tmp_path / "memory" / "facts")
    mem.save(
        MemoryFact(
            id="demo-ffmpeg",
            title="Demo usa ffmpeg local sin nube",
            domain="demo",
            body="El procesamiento de audio y video se ejecuta localmente con ffmpeg.",
            tags=("demo", "ffmpeg"),
        )
    )
    reg = GuardRegistry()
    code, resp = handle_runtime_event(
        "claude-code",
        EventType.PRE_PROMPT,
        {"prompt": "como procesa video demo con ffmpeg"},
        reg,
        memory_store=mem,
        memory_auto_recall=True,  # U11: apagado por defecto; aquí se prueba la maquinaria para cuando D6 lo reencienda
    )
    assert code == 0
    ctx = resp.get("hookSpecificOutput", {}).get("additionalContext", "")
    assert "[memory]" in ctx
    assert "demo-ffmpeg" in ctx


def test_cli_memory_migrate_and_dream_commands(tmp_path: Path, monkeypatch) -> None:
    src = tmp_path / "ext_mem"
    src.mkdir(parents=True)
    (src / "regla.md").write_text("# Regla ffmpeg\nAudio limpio local.\n", encoding="utf-8")

    monkeypatch.setenv("HARNESS_CODE_ROOT", str(Path(__file__).resolve().parents[1]))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("HARNESS_MEMORY_ROOT", str(tmp_path / "memory"))
    monkeypatch.setenv("HARNESS_DATA_ROOT", str(tmp_path / "data"))

    buf = StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    rc = cli_main(["memory", "migrate", "--from", str(src), "--json"])
    assert rc == 0
    mig = json.loads(buf.getvalue())
    assert mig["migrated"] == 1

    staging = DreamStagingStore(tmp_path / "state" / "dream")
    staging.stage(
        DreamProposal(
            id="C-20261127-01",
            title="Consolidar regla audio",
            domain="demo",
            body="Siempre medir LUFS antes y despues.",
            citations=(f"{src / 'regla.md'}:1",),  # TrustMem: la cita tiene que existir en local
        )
    )

    buf2 = StringIO()
    monkeypatch.setattr(sys, "stdout", buf2)
    assert cli_main(["dream", "validate", "C-20261127-01", "--json"]) == 0
    assert json.loads(buf2.getvalue())["ok"] is True

    # #28: la aprobación debe estar en un turno del dueño (estado `owner`)
    turns = tmp_path / "state" / "owner" / "owner_turns.jsonl"
    turns.parent.mkdir(parents=True, exist_ok=True)
    turns.write_text(
        json.dumps({"kind": "turn", "turn_hash": "hturn", "prompt": "Aprobado en prueba, adelante", "status": "owner"})
        + "\n",
        encoding="utf-8",
    )
    buf3 = StringIO()
    monkeypatch.setattr(sys, "stdout", buf3)
    assert (
        cli_main(
            ["dream", "promote", "C-20261127-01", "--approve-phrase", "Aprobado en prueba", "--turn", "hturn", "--json"]
        )
        == 0
    )
    assert "promoted" in json.loads(buf3.getvalue())
