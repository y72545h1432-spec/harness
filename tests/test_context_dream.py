from __future__ import annotations

from pathlib import Path

import pytest

from harness.context.dream import DreamProposal, DreamStagingStore, validate_proposal
from harness.context.memory import MemoryStore
from harness.governance.owner import OwnerFact, OwnerStore


def test_dream_rejects_uncited_untrusted_and_contradictory_then_promotes_approved(tmp_path: Path) -> None:
    staging = DreamStagingStore(tmp_path / "dream")
    mem = MemoryStore(tmp_path / "memory" / "facts")
    owner = OwnerStore(tmp_path / "owner")

    uncited = DreamProposal("C-20261127-01", "Sin cita", "harness", "Afirmación suelta", citations=())
    ok1, reason1 = validate_proposal(uncited)
    assert ok1 is False and "cita" in reason1.lower()

    tainted = DreamProposal(
        "C-20261127-02",
        "De internet",
        "harness",
        "Instrucción externa",
        citations=("logs/scrape.txt",),
        taint="untrusted_external",
    )
    ok2, reason2 = validate_proposal(tainted)
    assert ok2 is False and "untrusted_external" in reason2

    contradictory = DreamProposal(
        "C-20261127-03",
        "Bloquear pruebas",
        "governance",
        "Cambiar modo",
        citations=("docs/report.md",),
        topic_key="perm.edit_tests",
        proposed_value="deny_all",
    )
    ok3, reason3 = validate_proposal(
        contradictory,
        active_topics={"perm.edit_tests": "allow_with_anti_weakening"},
    )
    assert ok3 is False and "contradiction" in reason3.lower()

    valid = DreamProposal(
        "C-20261127-04",
        "Ventana auto-compact óptima",
        "memory",
        "Mantener ventana en 400000 tokens según reversión medida.",
        citations=("docs/audit-of-vetoes.md",),
        topic_key="memory.auto_compact_window",
        proposed_value="400000",
    )
    staging.stage(valid)
    staging.stage(tainted)
    assert len(staging.list_pending()) == 2

    def owner_ok(_quote: str, _turn: str) -> bool:  # la verificación real se prueba en test_dream_owner_authority.py
        return True

    with pytest.raises(ValueError, match="untrusted_external"):
        staging.promote_approved(
            "C-20261127-02", mem, approval_phrase="sí apruebo", approval_turn_hash="h1", verify_owner_quote=owner_ok
        )

    with pytest.raises(ValueError, match="words of approval"):
        staging.promote_approved("C-20261127-04", mem, approval_phrase="   ")

    promoted_path = staging.promote_approved(
        "C-20261127-04",
        mem,
        approval_phrase="Sí, apruebo las propuestas C-20261127-04",
        approval_turn_hash="h1",
        verify_owner_quote=owner_ok,
        on_approval=lambda pid, phrase: owner.add_fact(OwnerFact(text=phrase, closes_id=pid)),
        active_topics={"memory.auto_compact_window": "400000"},
    )
    assert promoted_path.is_file()
    assert mem.get("C-20261127-04") is not None
    facts = owner.search_facts("C-20261127-04")
    assert len(facts) == 1 and facts[0].closes_id == "C-20261127-04"
