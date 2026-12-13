"""C10 y Tarea 30: `harness knowledge lint` sobre un árbol de juguete en `tmp_path`, y el árbol real, que tiene que dar verde.

Además de lo que pide C10 (secciones `Method` y `Result`, enlaces relativos que resuelven, `.jsonl` válido), el lint
sostiene el CUJ 5: desde `knowledge/README.md` se llega a cada fichero en dos enlaces como mucho, y cada ficha de
`guards/sim.jsonl` es de una guarda registrada en el núcleo y al revés."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from harness.observability import knowledge_lint as kl

REPO = Path(__file__).resolve().parents[1]

GUARDS = {"alpha_guard": "SIM-001", "beta_guard": "SIM-002"}
PIECE = "# A lesson\n\n## Method\n\nHow it was measured.\n\n## Result\n\n3 of 40, on 2026-12-01.\n"


def _write(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _card(sim_id: str, component: str) -> str:
    return json.dumps({"id": sim_id, "component": component, "p90_ms": 1.0}) + "\n"


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """Un árbol que pasa: índice, plantilla, perfiles, una subcarpeta con su índice, una lección y las fichas."""
    root = tmp_path / "knowledge"
    _write(root, "README.md", "# Knowledge\n\n- [Template](TEMPLATE.md)\n- [Profiles](profiles.md)\n"
                              "- [Lessons](lessons/README.md)\n- [Guards](guards/)\n- [Site](https://example.com/x)\n"
                              "- [Top](#knowledge)\n")
    _write(root, "TEMPLATE.md", "# Template\n\nNo sections needed here.\n")
    _write(root, "profiles.md", "# Profiles\n")
    _write(root, "lessons/README.md", "# Lessons\n\n- [Green proves nothing](green.md#result)\n")
    _write(root, "lessons/green.md", PIECE + "\nSee [the index](../README.md).\n\n```\n[not a link](nowhere.md)\n```\n"
                                     "Inline `[code](nowhere.md)` too.\n")
    _write(root, "guards/README.md", "# Guards\n\n[The cards](sim.jsonl)\n")
    _write(root, "guards/sim.jsonl", _card("SIM-001", "alpha_guard") + _card("SIM-002", "beta_guard"))
    return root


def _reasons(problems: list[kl.Problem]) -> list[str]:
    return [str(p) for p in problems]


def test_a_correct_tree_is_green(tree: Path) -> None:
    assert kl.lint(tree, guards=GUARDS) == []


def test_a_piece_without_method_or_result_is_red_with_file_and_reason(tree: Path) -> None:
    _write(tree, "lessons/no_method.md", "# X\n\n## Result\n\n1.\n")
    _write(tree, "lessons/no_result.md", "# Y\n\n## Method\n\nA.\n")
    _write(tree, "lessons/README.md", "# Lessons\n\n- [a](green.md)\n- [b](no_method.md)\n- [c](no_result.md)\n")
    out = _reasons(kl.lint(tree, guards=GUARDS))
    assert out == ["knowledge/lessons/no_method.md: missing the section `Method`",
                   "knowledge/lessons/no_result.md: missing the section `Result`"]


def test_a_word_in_the_text_is_not_a_section(tree: Path) -> None:
    _write(tree, "lessons/green.md", "# Z\n\nThe Method and the Result are in the prose only.\n")
    out = _reasons(kl.lint(tree, guards=GUARDS))
    assert "knowledge/lessons/green.md: missing the section `Method`" in out


def test_a_broken_relative_link_is_red_and_external_ones_are_not_followed(tree: Path) -> None:
    _write(tree, "lessons/green.md", PIECE + "\n[gone](../missing.md) and [web](http://example.org/y)\n")
    assert _reasons(kl.lint(tree, guards=GUARDS)) == ["knowledge/lessons/green.md:11: broken link `../missing.md`"]


def test_an_invalid_jsonl_line_is_red_with_its_line(tree: Path) -> None:
    _write(tree, "guards/sim.jsonl", _card("SIM-001", "alpha_guard") + "{not json\n" + _card("SIM-002", "beta_guard"))
    assert _reasons(kl.lint(tree, guards=GUARDS)) == ["knowledge/guards/sim.jsonl:2: not valid JSON"]


def test_a_file_nobody_links_is_red(tree: Path) -> None:
    _write(tree, "lessons/orphan.md", PIECE)
    assert _reasons(kl.lint(tree, guards=GUARDS)) == [
        "knowledge/lessons/orphan.md: not reachable from README.md in two links"]


def test_three_links_away_is_too_far(tree: Path) -> None:
    _write(tree, "lessons/green.md", PIECE + "\n[deeper](deep.md)\n")
    _write(tree, "lessons/deep.md", PIECE)
    assert _reasons(kl.lint(tree, guards=GUARDS)) == [
        "knowledge/lessons/deep.md: not reachable from README.md in two links"]


def test_without_an_index_nothing_is_reachable(tree: Path) -> None:
    (tree / "README.md").unlink()
    out = _reasons(kl.lint(tree, guards=GUARDS))
    assert out[0] == "knowledge/README.md: the index is missing"
    assert "knowledge/TEMPLATE.md: not reachable from README.md in two links" in out


def test_each_card_has_its_guard_and_each_guard_its_card(tree: Path) -> None:
    _write(tree, "guards/sim.jsonl", _card("SIM-001", "alpha_guard") + _card("SIM-009", "gone_guard"))
    out = _reasons(kl.lint(tree, guards=GUARDS | {"gamma_guard": "SIM-003"}))
    assert out == [
        "knowledge/guards/sim.jsonl:2: card SIM-009 is for `gone_guard`, which is not a guard of the core",
        "knowledge/guards/sim.jsonl: guard `beta_guard` has no card SIM-002",
        "knowledge/guards/sim.jsonl: guard `gamma_guard` has no card SIM-003",
    ]


def test_a_card_under_another_id_is_red(tree: Path) -> None:
    _write(tree, "guards/sim.jsonl", _card("SIM-001", "alpha_guard") + _card("SIM-007", "beta_guard"))
    out = _reasons(kl.lint(tree, guards=GUARDS))
    assert out == ["knowledge/guards/sim.jsonl:2: card SIM-007 is for `beta_guard`, whose card is SIM-002",
                   "knowledge/guards/sim.jsonl: guard `beta_guard` has no card SIM-002"]


def test_the_core_guards_are_the_registered_ones() -> None:
    from harness.governance.guards import ALWAYS_ON_GUARDS

    core = kl.core_guards()
    assert set(ALWAYS_ON_GUARDS) <= set(core) and all(v.startswith("SIM-") for v in core.values())


def _cli(root: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(REPO), "HARNESS_OVERLAY": "none", "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, "-X", "utf8", "-m", "harness", "knowledge", "lint", "--root", str(root)],
                          capture_output=True, text=True, encoding="utf-8", env=env, cwd=root.parent, timeout=120)


def test_the_cli_is_green_on_a_good_tree_and_red_with_file_and_reason(tree: Path) -> None:
    shutil.copy(REPO / "knowledge" / "guards" / "sim.jsonl", tree / "guards" / "sim.jsonl")  # las guardas de verdad
    ok = _cli(tree)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "0 problems" in ok.stdout
    _write(tree, "lessons/orphan.md", "# no sections\n")
    bad = _cli(tree)
    assert bad.returncode == 1
    assert "knowledge/lessons/orphan.md: missing the section `Method`" in bad.stdout
    assert "knowledge/lessons/orphan.md: not reachable from README.md in two links" in bad.stdout


def test_the_gate_and_the_ci_run_it() -> None:
    assert "-m harness knowledge lint" in (REPO / "AGENTS.md").read_text(encoding="utf-8")
    assert "-m harness knowledge lint" in (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def test_the_real_tree_is_green(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HARNESS_OVERLAY", "none")     # the overlay must not change what the core registers
    assert _reasons(kl.lint(REPO / "knowledge", guards=kl.core_guards())) == []


# Huecos que encontró la revisión del 2026-12-12: cada uno pasaba en verde antes.

def test_a_link_with_the_wrong_case_is_broken_even_on_windows(tree: Path) -> None:
    _write(tree, "lessons/README.md", "# Lessons\n\n- [Green](Green.md)\n- [Again](green.md)\n")
    _write(tree, "README.md", (tree / "README.md").read_text(encoding="utf-8") + "- [Odd](Lessons/green.md)\n")
    assert _reasons(kl.lint(tree, guards=GUARDS)) == [
        "knowledge/lessons/README.md:3: broken link `Green.md`",
        "knowledge/README.md:9: broken link `Lessons/green.md`",
    ]


def test_a_link_to_a_folder_with_the_wrong_case_is_broken(tree: Path) -> None:
    _write(tree, "lessons/green.md", PIECE + "\n[guards](../Guards/)\n")
    assert _reasons(kl.lint(tree, guards=GUARDS)) == ["knowledge/lessons/green.md:11: broken link `../Guards/`"]


@pytest.mark.parametrize("link", ["C:/knowledge/README.md", "c:\\knowledge\\README.md", "file:///C:/knowledge/README.md",
                                  "file:README.md"])
def test_an_absolute_or_file_link_is_broken(tree: Path, link: str) -> None:
    _write(tree, "lessons/green.md", PIECE + f"\n[local]({link})\n")
    assert _reasons(kl.lint(tree, guards=GUARDS)) == [f"knowledge/lessons/green.md:11: broken link `{link}`"]


def test_a_link_to_a_missing_file_with_an_anchor_is_broken(tree: Path) -> None:
    _write(tree, "lessons/green.md", PIECE + "\n[gone](gone.md#result)\n")
    assert _reasons(kl.lint(tree, guards=GUARDS)) == ["knowledge/lessons/green.md:11: broken link `gone.md#result`"]


def test_an_empty_method_or_result_is_red(tree: Path) -> None:
    _write(tree, "lessons/green.md", "# A lesson\n\n## Method\n\n## Result\n\n   \n```\n```\n")
    assert _reasons(kl.lint(tree, guards=GUARDS)) == ["knowledge/lessons/green.md: the section `Method` is empty",
                                                      "knowledge/lessons/green.md: the section `Result` is empty"]


def test_a_section_with_only_a_subheading_is_not_empty(tree: Path) -> None:
    _write(tree, "lessons/green.md", "# A\n\n## Method\n\n### First run\n\nTimed it.\n\n## Result\n\n- 3 of 40.\n")
    assert kl.lint(tree, guards=GUARDS) == []


def test_a_readme_below_the_first_level_needs_its_sections(tree: Path) -> None:
    _write(tree, "lessons/README.md", "# Lessons\n\n- [Green](green.md)\n- [Topic](topic/README.md)\n")
    _write(tree, "lessons/topic/README.md", "# A topic\n\nNo sections.\n")
    assert _reasons(kl.lint(tree, guards=GUARDS)) == [
        "knowledge/lessons/topic/README.md: missing the section `Method`",
        "knowledge/lessons/topic/README.md: missing the section `Result`",
    ]


def test_an_unclosed_code_block_is_red(tree: Path) -> None:
    _write(tree, "lessons/green.md", PIECE + "\n```python\nprint(1)\n")
    assert _reasons(kl.lint(tree, guards=GUARDS)) == ["knowledge/lessons/green.md:11: code block never closed"]


def test_a_reference_link_without_its_definition_is_red(tree: Path) -> None:
    _write(tree, "lessons/green.md", PIECE + "\nSee [the index][idx] and [the cards][Cards] and [Top][].\n\n"
                                             "[cards]: ../guards/sim.jsonl\n[top]: ../README.md\n")
    assert _reasons(kl.lint(tree, guards=GUARDS)) == ["knowledge/lessons/green.md:11: undefined reference `[idx]`"]
