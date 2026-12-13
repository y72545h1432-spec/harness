"""TrustMem: una cita de dream tiene que existir en local (auditoría del 2 dic: cualquier texto pasaba)."""

from __future__ import annotations

from harness.context.dream import DreamProposal, citation_resolves, validate_proposal


def _prop(*cites: str) -> DreamProposal:
    return DreamProposal(id="C-20261202-01", title="t", domain="d", body="b", citations=cites)


def test_existing_file_and_line_resolve(tmp_path):
    (tmp_path / "a.md").write_text("uno\ndos\n", encoding="utf-8")
    assert citation_resolves("a.md", [tmp_path])
    assert citation_resolves("a.md:2", [tmp_path])
    assert citation_resolves(str(tmp_path / "a.md") + ":1", [])


def test_missing_file_line_past_end_or_url_do_not_resolve(tmp_path):
    (tmp_path / "a.md").write_text("uno\n", encoding="utf-8")
    assert not citation_resolves("nonexistent/x.md:99", [tmp_path])
    assert not citation_resolves("a.md:5", [tmp_path])
    assert not citation_resolves("https://example.org/a.md", [tmp_path])


def test_validate_rejects_invented_citation_only_when_roots_given(tmp_path):
    (tmp_path / "a.md").write_text("uno\n", encoding="utf-8")
    ok, reason = validate_proposal(_prop("a.md:1", "nonexistent/x.md:99"), cite_roots=[tmp_path])
    assert not ok and "nonexistent/x.md:99" in reason
    assert validate_proposal(_prop("a.md:1"), cite_roots=[tmp_path])[0]
    # sin raíces se conserva el comportamiento anterior (cita no vacía)
    assert validate_proposal(_prop("nonexistent/x.md:99"))[0]


def test_transcript_citation_resolves_only_if_the_transcript_has_that_line(tmp_path):
    proj = tmp_path / ".claude" / "projects" / "C--x"
    proj.mkdir(parents=True)
    (proj / "abc-123.jsonl").write_text("{}\n{}\n{}\n", encoding="utf-8")
    assert citation_resolves("transcript:abc-123#L3", [tmp_path])
    assert not citation_resolves("transcript:abc-123#L4", [tmp_path])
    assert not citation_resolves("transcript:abc#L10", [tmp_path])
