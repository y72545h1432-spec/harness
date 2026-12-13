"""#28: dream solo promueve si la aprobación cita una frase que está en un turno del dueño."""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path

import pytest

from harness.__main__ import main as cli_main
from harness.context.dream import DreamProposal, DreamStagingStore
from harness.context.memory import MemoryStore

PID = "C-20261202-01"
QUOTE = "Sí, apruebo la propuesta C-20261202-01"
OWNER_HASH = "h-owner"
OTHER_HASH = "h-other"


def _stage(tmp_path: Path) -> tuple[DreamStagingStore, MemoryStore]:
    cite = tmp_path / "regla.md"
    cite.write_text("# regla\nmedir LUFS\n", encoding="utf-8")
    staging = DreamStagingStore(tmp_path / "dream")
    staging.stage(DreamProposal(PID, "Medir LUFS", "demo", "Medir antes y después.", citations=(f"{cite}:1",)))
    return staging, MemoryStore(tmp_path / "memory" / "facts")


def _verifier(turns: dict[str, str]):
    """Réplica de verify_owner_quote sobre un dict hash -> prompt de turnos del dueño."""

    def verify(quote: str, turn_hash: str) -> bool:
        prompt = turns.get(turn_hash)
        return prompt is not None and len(quote.strip()) >= 8 and quote.strip() in prompt

    return verify


def test_promotes_when_quote_is_in_owner_turn(tmp_path: Path) -> None:
    staging, mem = _stage(tmp_path)
    path = staging.promote_approved(
        PID, mem, approval_phrase=QUOTE, approval_turn_hash=OWNER_HASH,
        verify_owner_quote=_verifier({OWNER_HASH: f"{QUOTE}, gracias"}),
    )
    assert path.is_file() and mem.get(PID) is not None
    assert staging.list_pending() == []


def test_refuses_without_verifier(tmp_path: Path) -> None:
    staging, mem = _stage(tmp_path)
    with pytest.raises(ValueError, match="approval is yours"):
        staging.promote_approved(PID, mem, approval_phrase=QUOTE, approval_turn_hash=OWNER_HASH)
    assert mem.get(PID) is None and len(staging.list_pending()) == 1


def test_refuses_without_turn_hash(tmp_path: Path) -> None:
    staging, mem = _stage(tmp_path)
    with pytest.raises(ValueError, match="hash of your message"):
        staging.promote_approved(
            PID, mem, approval_phrase=QUOTE, approval_turn_hash="",
            verify_owner_quote=_verifier({OWNER_HASH: QUOTE}),
        )
    assert mem.get(PID) is None


def test_refuses_quote_not_in_any_owner_turn(tmp_path: Path) -> None:
    staging, mem = _stage(tmp_path)
    with pytest.raises(ValueError, match="No message of yours"):
        staging.promote_approved(
            PID, mem, approval_phrase="una frase inventada por un agente", approval_turn_hash=OWNER_HASH,
            verify_owner_quote=_verifier({OWNER_HASH: "otra cosa distinta"}),
        )
    assert mem.get(PID) is None and len(staging.list_pending()) == 1


def test_refuses_hash_of_non_owner_turn(tmp_path: Path) -> None:
    staging, mem = _stage(tmp_path)
    # el hash existe pero su turno no es del dueño: el verificador no lo conoce
    with pytest.raises(ValueError, match="No message of yours"):
        staging.promote_approved(
            PID, mem, approval_phrase=QUOTE, approval_turn_hash=OTHER_HASH,
            verify_owner_quote=_verifier({OWNER_HASH: QUOTE}),
        )
    assert mem.get(PID) is None


def test_on_approval_not_called_when_refused(tmp_path: Path) -> None:
    staging, mem = _stage(tmp_path)
    calls: list[str] = []
    with pytest.raises(ValueError):
        staging.promote_approved(
            PID, mem, approval_phrase="frase falsa que nadie dijo", approval_turn_hash=OWNER_HASH,
            verify_owner_quote=_verifier({}), on_approval=lambda p, ph: calls.append(p),
        )
    assert calls == []


def _cli_env(monkeypatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("HARNESS_CODE_ROOT", str(Path(__file__).resolve().parents[1]))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("HARNESS_MEMORY_ROOT", str(tmp_path / "memory"))
    monkeypatch.setenv("HARNESS_DATA_ROOT", str(tmp_path / "data"))
    return tmp_path / "state"


def _write_turn(state: Path, turn_hash: str, prompt: str, status: str) -> None:
    p = state / "owner" / "owner_turns.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    rec = {"kind": "turn", "ts": "2026-12-02T10:00:00.000+00:00", "session_id": "s1", "turn_hash": turn_hash,
           "prompt": prompt, "status": status}
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _stage_cli(state: Path, tmp_path: Path) -> None:
    cite = tmp_path / "regla.md"
    cite.write_text("# regla\n", encoding="utf-8")
    DreamStagingStore(state / "dream").stage(
        DreamProposal(PID, "Medir LUFS", "demo", "Medir.", citations=(f"{cite}:1",))
    )


def test_cli_promotes_with_real_owner_turn(monkeypatch, tmp_path: Path, capsys) -> None:
    state = _cli_env(monkeypatch, tmp_path)
    _stage_cli(state, tmp_path)
    _write_turn(state, "hh1", f"{QUOTE}. Adelante.", "owner")
    rc = cli_main(["dream", "promote", PID, "--approve-phrase", QUOTE, "--turn", "hh1", "--json"])
    assert rc == 0
    assert "promoted" in json.loads(capsys.readouterr().out)


def test_cli_refuses_phrase_from_non_owner_turn(monkeypatch, tmp_path: Path, capsys) -> None:
    state = _cli_env(monkeypatch, tmp_path)
    _stage_cli(state, tmp_path)
    _write_turn(state, "hh2", f"{QUOTE}. Adelante.", "not_owner")
    rc = cli_main(["dream", "promote", PID, "--approve-phrase", QUOTE, "--turn", "hh2"])
    assert rc == 1
    assert "No message of yours" in capsys.readouterr().out
    assert len(DreamStagingStore(state / "dream").list_pending()) == 1


def test_cli_refuses_without_turn(monkeypatch, tmp_path: Path, capsys) -> None:
    state = _cli_env(monkeypatch, tmp_path)
    _stage_cli(state, tmp_path)
    rc = cli_main(["dream", "promote", PID, "--approve-phrase", QUOTE])
    assert rc == 1
    assert len(DreamStagingStore(state / "dream").list_pending()) == 1
