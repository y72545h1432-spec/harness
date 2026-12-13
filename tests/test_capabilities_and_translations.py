"""CAPABILITIES.md lists everything the core does, and no translation falls behind its source."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.__main__ import build_parser
from harness.observability import capabilities, translations

REPO = Path(__file__).resolve().parents[1]


def test_capabilities_page_is_up_to_date() -> None:
    parser, _sub = build_parser()
    assert not capabilities.stale(REPO, parser), "run `python -X utf8 -m harness knowledge capabilities` and commit CAPABILITIES.md"


def test_capabilities_page_names_every_core_command_and_skill() -> None:
    parser, sub = build_parser()
    text = capabilities.render(REPO, parser)
    for name in sub.choices:
        assert f"`harness {name}`" in text
    for skill in (REPO / "skills").glob("*/SKILL.md"):
        assert f"`{skill.parent.name}`" in text


def test_every_translation_is_up_to_date() -> None:
    assert translations.translations(REPO), "README.es.md is expected; a moved folder cannot leave this test green"
    assert translations.problems(REPO) == []


def test_a_changed_source_makes_its_translation_stale(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("Hello\n", encoding="utf-8")
    (tmp_path / "README.es.md").write_text("Hola\n", encoding="utf-8")
    assert "not a stamp" in translations.problems(tmp_path)[0]

    translations.stamp(tmp_path / "README.es.md")
    assert translations.problems(tmp_path) == []
    assert (tmp_path / "README.es.md").read_text(encoding="utf-8").splitlines()[1] == "Hola"

    (tmp_path / "README.md").write_text("Hello, world\n", encoding="utf-8")
    assert "changed after it was translated" in translations.problems(tmp_path)[0]


def test_line_endings_do_not_make_a_translation_stale(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_bytes(b"Hello\n")
    (tmp_path / "README.es.md").write_text("Hola\n", encoding="utf-8")
    translations.stamp(tmp_path / "README.es.md")
    (tmp_path / "README.md").write_bytes(b"Hello\r\n")
    assert translations.problems(tmp_path) == []


def test_stamp_refuses_a_file_without_a_source(tmp_path: Path) -> None:
    (tmp_path / "GUIDE.es.md").write_text("Hola\n", encoding="utf-8")
    with pytest.raises(ValueError):
        translations.stamp(tmp_path / "GUIDE.es.md")
