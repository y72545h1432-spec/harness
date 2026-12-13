"""Regression tests closing false-green checks in conformance, doctor, skills, knowledge_lint, and README."""

from __future__ import annotations

import json
from pathlib import Path

from harness.lifecycle.skills import _parse_skill_frontmatter
from harness.observability import doctor, knowledge_lint
from harness.verification import conformance

REPO = Path(__file__).resolve().parents[1]


def test_conformance_classify_rejects_wrong_guard_decision_attribution() -> None:
    case = {"expected": "deny", "layer": "guard:guard_a"}
    # guard_a only warned while guard_b denied -> must NOT classify as match!
    status, note = conformance.classify(case, "deny", {"guard_a": "warn", "guard_b": "deny"})
    assert status == "mismatch"
    assert "guard_a" in note

    status_ok, _ = conformance.classify(case, "deny", {"guard_a": "deny", "guard_b": "warn"})
    assert status_ok == "match"


def test_doctor_imported_harness_layers_catches_top_level_and_relative_imports(tmp_path: Path) -> None:
    mod = tmp_path / "harness" / "execution" / "probe.py"
    mod.parent.mkdir(parents=True)
    mod.write_text(
        "from harness import observability\n"
        "from ..governance import guards\n",
        encoding="utf-8",
    )
    layers = doctor._imported_harness_layers(mod)
    assert "observability" in layers
    assert "governance" in layers


def test_skills_frontmatter_parses_multiline_folded_description() -> None:
    skill_md = REPO / "skills" / "orchestrate-lead-session" / "SKILL.md"
    name, desc, _ = _parse_skill_frontmatter(skill_md)
    assert name == "orchestrate-lead-session"
    assert desc != ">-"
    assert len(desc) > 40


def test_knowledge_lint_flags_dir_without_readme_and_duplicate_sim_cards(tmp_path: Path) -> None:
    (tmp_path / "empty_dir").mkdir()
    (tmp_path / "README.md").write_text("# Root\n\nSee [empty](empty_dir).\n", encoding="utf-8")
    probs = knowledge_lint.lint(tmp_path)
    assert any("empty_dir" in str(p) for p in probs)

    sim_file = tmp_path / "sim.jsonl"
    card = json.dumps({"id": "SIM-001", "component": "g1"})
    sim_file.write_text(f"{card}\n{card}\n", encoding="utf-8")
    card_probs = knowledge_lint._card_problems(sim_file, "guards/sim.jsonl", {"g1": "SIM-001"})
    assert any("duplicate" in p.reason.lower() for p in card_probs)


def test_readme_general_profile_skill_count_matches_manifest() -> None:
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "seven skills" in readme.lower()
    assert "five skills" not in readme.lower()
