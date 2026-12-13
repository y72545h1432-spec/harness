"""Tests for Harness Science CLI: `knowledge evidence`, `knowledge new`, and `dev gate`."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from harness.observability import knowledge_guards, knowledge_lint

REPO = Path(__file__).resolve().parents[1]


def test_knowledge_evidence_renders_every_core_guard() -> None:
    text = knowledge_guards.render_evidence_table(REPO)
    assert "# Evidence" in text
    assert "| Guard | SIM | Profile | Events | Bank (stop / pass) | p90 | FP rate |" in text
    for g in knowledge_guards.core_guard_info():
        assert f"`{g.id}`" in text
        assert g.sim_id in text


def test_knowledge_scaffold_piece_creates_lintable_file_and_index_link(tmp_path: Path) -> None:
    kroot = tmp_path / "knowledge"
    (kroot / "lessons").mkdir(parents=True)
    (kroot / "README.md").write_text("# Knowledge\n\n- [Lessons](lessons/README.md)\n- [Template](TEMPLATE.md)\n", encoding="utf-8")
    (kroot / "lessons" / "README.md").write_text("# Lessons\n\n", encoding="utf-8")
    (kroot / "TEMPLATE.md").write_text((REPO / "knowledge" / "TEMPLATE.md").read_text(encoding="utf-8"), encoding="utf-8")

    created = knowledge_guards.scaffold_piece(kroot, kind="lesson", slug="demo-finding", title="Does X work?")
    assert created == kroot / "lessons" / "demo-finding.md"
    content = created.read_text(encoding="utf-8")
    assert "# Does X work?" in content
    assert "## How to reproduce" in content
    assert "## What would falsify this" in content
    assert "(demo-finding.md)" in (kroot / "lessons" / "README.md").read_text(encoding="utf-8")
    assert knowledge_lint.lint(kroot) == []


def test_dev_gate_no_pytest_passes_in_isolated_state() -> None:
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "harness", "dev", "gate", "--no-pytest"],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr
    assert "DEV GATE [PASS]" in proc.stdout
