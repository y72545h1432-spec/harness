from __future__ import annotations

from pathlib import Path

import pytest

from harness.lifecycle.multisession import MailboxMessage, MultisesionStore
from harness.lifecycle.skills import audit_skills_budget, discover_skills, search_skills


def test_multisession_lock_exclusivity_ttl_and_release(tmp_path: Path) -> None:
    ms = MultisesionStore(tmp_path / "state")
    ok1, _ = ms.acquire_lock("gpu", "sess-a", scope="global", ttl_seconds=60.0, now=100.0)
    ok2, holder = ms.acquire_lock("gpu", "sess-b", scope="global", ttl_seconds=60.0, now=120.0)
    assert ok1 is True
    assert ok2 is False and holder.owner_session == "sess-a"

    # Expira tras TTL
    ok3, _ = ms.acquire_lock("gpu", "sess-b", scope="global", ttl_seconds=60.0, now=165.0)
    assert ok3 is True
    assert ms.release_lock("gpu", "sess-a", scope="global") is False
    assert ms.release_lock("gpu", "sess-b", scope="global") is True


def test_multisession_mailbox_peek_consume_ack_dead_letters_and_rule25(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="never authorizes"):
        MailboxMessage("m0", "a", "b", "handoff", "x", can_authorize=True)

    ms = MultisesionStore(tmp_path / "state")
    m_info = ms.send_message("a", "b", "info", "dato simple", requires_ack=False, now=100.0)
    m_ack = ms.send_message("a", "b", "handoff", "requiere acuse", requires_ack=True, ttl_seconds=30.0, now=100.0)

    assert len(ms.peek_inbox("b")) == 2
    assert len(ms.peek_inbox("b")) == 2  # peek no consume
    delivered = ms.consume_inbox("b")
    assert [m.id for m in delivered] == [m_info.id, m_ack.id]
    # m_info consumido, m_ack sigue vivo hasta ack
    assert [m.id for m in ms.peek_inbox("b")] == [m_ack.id]

    assert [m.id for m in ms.dead_letters(now=135.0)] == [m_ack.id]
    assert ms.ack_message(m_ack.id) is True
    assert ms.dead_letters(now=135.0) == []


def test_skills_discovery_budget_and_search(tmp_path: Path) -> None:
    skills_dir = tmp_path / "skills"
    (skills_dir / "valid-skill").mkdir(parents=True)
    (skills_dir / "valid-skill" / "SKILL.md").write_text(
        "---\nname: valid-skill\ndescription: Verifica seguridad de instalador Windows.\n---\n\nCuerpo.\n",
        encoding="utf-8",
    )
    (skills_dir / "other-skill").mkdir()
    (skills_dir / "other-skill" / "SKILL.md").write_text(
        "---\nname: other-skill\ndescription: " + ("x" * 600) + "\n---\n",
        encoding="utf-8",
    )
    (skills_dir / "empty-dir").mkdir()

    found, issues = discover_skills(skills_dir)
    assert len(found) == 2
    assert any("empty-dir" in i for i in issues)

    audit = audit_skills_budget(skills_dir, max_total_desc_bytes=5000, max_single_desc_bytes=400)
    assert audit.ok is False
    assert any("other-skill" in i for i in audit.issues)

    hits = search_skills(found, "instalador windows")
    assert [h.name for h in hits] == ["valid-skill"]
