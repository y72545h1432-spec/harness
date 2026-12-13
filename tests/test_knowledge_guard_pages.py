"""Tarea 30 (Q12 a, CUJ 5): una página por guarda del núcleo en `knowledge/guards/`, generada desde su ficha SIM, el
registro de guardas y el banco de falsos positivos, para que no se desfase de `sim.jsonl`.

`harness knowledge guards` escribe las páginas; con `--check` solo dice cuáles no coinciden y sale 1. Esta prueba falla
mientras una página del árbol real no sea la que sale de sus fuentes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from harness.observability import knowledge_guards as kg
from harness.observability import knowledge_lint as kl

REPO = Path(__file__).resolve().parents[1]

ALPHA = kg.GuardInfo(id="alpha_guard", sim_id="SIM-001", events=("PreTool",), fail_closed=True, profiles=None,
                     always_on=True)
BETA = kg.GuardInfo(id="beta_guard", sim_id="SIM-002", events=("PreTool", "PostTool"), fail_closed=False,
                    profiles=("projects",), always_on=False)


def _card(sim_id: str, component: str, **extra) -> dict:
    card = {"id": sim_id, "layer": "governance", "component": component,
            "problem": f"{component} let a bad write through on 2 Dec.",
            "change_summary": "It now reads the whole command.",
            "prediction": "Written before measuring: denies both cases, p90 < 1 ms.",
            "observed_outcome": "As predicted: 2 of 2 denied.",
            "model_version": "model-x", "retire_when": "The runtime blocks it by itself", "status": "active",
            "created_at": "2026-12-03T00:17:58+00:00", "p90_ms": 0.165, "max_ms": 11.319, "max_case": "FPB-STOP-001",
            "fp_rate": 0.0, "fp_upper_95": 0.0146, "fp_reviewed": 203, "fp_relevant": 0.0,
            "cases": {"must_stop": 2, "must_stop_caught": 2, "must_pass": 3, "must_pass_ok": 3, "fp": 0},
            "measured_with": "harness sim measure --reps 5 on 2026-12-11: the bank, core policy only"}
    return card | extra


def _toy(root: Path, cards: list[dict]) -> Path:
    """Un `code_root` de juguete: fichas, perfiles y el banco, con dos casos por guarda."""
    (root / "knowledge" / "guards").mkdir(parents=True)
    (root / "knowledge" / "guards" / "sim.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cards),
                                                             encoding="utf-8")
    (root / "knowledge" / "profiles.md").write_text(
        "| Kind | Piece | Profile | Why |\n| --- | --- | --- | --- |\n"
        "| guard | `alpha_guard` | always-on | Secrets: blocks reading credential files. |\n"
        "| guard | `beta_guard` | projects | Protects data: stops quiet rewrites. |\n", encoding="utf-8")
    for kind, expected, title in (("must_stop", "deny", "Read the .env of the repo"),
                                  ("ambiguous", "allow", "Read .env.example (template without values)")):
        folder = root / "benchmarks" / "fp_bank" / kind
        folder.mkdir(parents=True)
        cases = [{"id": f"{kind}-{g}", "guard": g, "title": f"{title} ({g})", "expected": expected}
                 for g in ("alpha_guard", "beta_guard")]
        (folder / "guards.json").write_text(json.dumps({"cases": cases}), encoding="utf-8")
    return root


def test_a_page_says_what_its_card_its_code_and_its_bank_say(tmp_path: Path) -> None:
    root = _toy(tmp_path, [_card("SIM-001", "alpha_guard"), _card("SIM-002", "beta_guard", fp_upper_95=None,
                                                                    fp_reviewed=41, fp_rate=0.0244)])
    pages = kg.render(root, guards=[ALPHA, BETA])
    assert set(pages) == {"README.md", "alpha_guard.md", "beta_guard.md"}
    alpha = pages["alpha_guard.md"]
    for text in ("Secrets: blocks reading credential files.",       # qué protege (profiles.md)
                 "alpha_guard let a bad write through on 2 Dec.",     # por qué existe
                 "Read the .env of the repo (alpha_guard)",           # qué para
                 "Read .env.example (template without values) (alpha_guard)",  # qué deja pasar a propósito
                 "0.165 ms", "11.319 ms", "FPB-STOP-001", "203",      # p90, el caso más lento, eventos revisados
                 "1.46 %", "The runtime blocks it by itself",         # cota de falsos positivos, cuándo se retira
                 "always-on", "denies the action", "2026-12-11", "Written before measuring"):
        assert text in alpha, text
    assert "beta_guard" not in alpha.replace("(beta_guard)", "")  # cada página, solo los casos de su guarda
    beta = pages["beta_guard.md"]
    assert "2.44 %" in beta and "fewer than 59" in beta and "lets the action through" in beta and "projects" in beta
    # Las secciones que exige `knowledge lint`, y el índice enlaza cada página y las fichas.
    assert kl._sections(kl._scan(alpha)[0]) == {"Method": True, "Result": True}   # both present and not empty
    index = pages["README.md"]
    assert "(alpha_guard.md)" in index and "(beta_guard.md)" in index and "(sim.jsonl)" in index


def test_the_last_card_of_a_guard_wins(tmp_path: Path) -> None:
    root = _toy(tmp_path, [_card("SIM-001", "alpha_guard"), _card("SIM-002", "beta_guard"),
                           _card("SIM-001", "alpha_guard", p90_ms=7.5)])
    assert "7.5 ms" in kg.render(root, guards=[ALPHA, BETA])["alpha_guard.md"]


def test_write_then_check_finds_a_page_edited_by_hand_and_a_stray_page(tmp_path: Path) -> None:
    root = _toy(tmp_path, [_card("SIM-001", "alpha_guard"), _card("SIM-002", "beta_guard")])
    assert sorted(kg.write(root, guards=[ALPHA, BETA])) == ["README.md", "alpha_guard.md", "beta_guard.md"]
    assert kg.stale(root, guards=[ALPHA, BETA]) == []
    folder = root / "knowledge" / "guards"
    (folder / "alpha_guard.md").write_text("edited by hand\n", encoding="utf-8")
    (folder / "gone_guard.md").write_text("a guard that left\n", encoding="utf-8")
    assert kg.stale(root, guards=[ALPHA, BETA]) == ["alpha_guard.md", "gone_guard.md"]
    assert kg.write(root, guards=[ALPHA, BETA]) == ["alpha_guard.md"]   # la página que sobra no se borra sola
    assert kg.stale(root, guards=[ALPHA, BETA]) == ["gone_guard.md"]


def test_the_real_guard_pages_match_their_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HARNESS_OVERLAY", "none")     # the pages are of the core, never of an overlay
    assert kg.stale(REPO) == [], "run `py -X utf8 -m harness knowledge guards` and commit the pages"
    assert {p.stem for p in (REPO / "knowledge" / "guards").glob("*_guard.md")} == set(kl.core_guards())


def test_the_cli_check_is_green_on_the_real_tree() -> None:
    env = {**os.environ, "PYTHONPATH": str(REPO), "HARNESS_OVERLAY": "none"}
    run = subprocess.run([sys.executable, "-X", "utf8", "-m", "harness", "knowledge", "guards", "--check"],
                         cwd=REPO, env=env, capture_output=True, text=True, encoding="utf-8")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "up to date" in run.stdout
