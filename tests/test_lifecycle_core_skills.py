"""Pruebas del catálogo canónico de skills del núcleo."""

from __future__ import annotations

import json
from pathlib import Path

from harness.governance.policy import sweep_ghosts
from harness.lifecycle.skills import audit_skills_budget, discover_skills, filter_active_skills, plan_skills
from harness.tools.deploy import load_skill_plan


def test_canonical_core_skills_and_zero_ghosts(live_overlay: Path | None, live_compiled: Path) -> None:
    repo = Path(__file__).resolve().parents[1]
    manifest = json.loads((repo / "skills" / "manifest.json").read_text(encoding="utf-8"))
    expected = {e["name"] for e in manifest["keep_core"]} | set(manifest.get("consolidate_groups", {}).keys())
    assert len(expected) == 8  # Q6 (Tarea 15A) más optimize-system (PR 9) y recombine-parts (PR 10): las demás viven en la capa

    discovered, errors = discover_skills(repo / "skills")
    assert errors == []
    assert {s.name for s in discovered} == expected

    # Con la capa cargada se mide la unión que despliega `deploy` (núcleo + capa, stubs incluidos): presupuesto,
    # frontmatter, retiradas y fantasmas no pueden quedarse en las del núcleo (ronda 1, M1).
    ov_skills = live_overlay / "skills" if live_overlay is not None else None
    if ov_skills is not None and not (ov_skills / "manifest.json").is_file():
        ov_skills = None
    plan = load_skill_plan(repo / "skills", ov_skills)
    union, errors = plan_skills(plan, repo / "skills", include_stubs=True)
    assert errors == []
    assert {s.name for s in union} == set(plan.names)
    assert len(union) == 8 + (len(plan.canon) if ov_skills is not None else 0)

    budget = audit_skills_budget(union, max_total_bytes=12000)
    assert budget.ok, budget

    filters_path = live_compiled / "catalog_filters.json"
    retired = json.loads(filters_path.read_text(encoding="utf-8")).get("retired_skills", [])
    active = filter_active_skills(union, retired)
    assert len(active) == len(union)

    for root in [repo / "skills"] + ([ov_skills] if ov_skills is not None else []):
        assert sweep_ghosts(root, filters_path) == [], root


def test_skills_manifest_structure() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    data = json.loads((repo_root / "skills" / "manifest.json").read_text(encoding="utf-8"))
    assert len(data["keep_core"]) == 8  # Q6 más optimize-system y recombine-parts (Tarea 15A): el resto vive en <overlay>/skills/
    assert all(set(e) == {"name", "profiles"} for e in data["keep_core"])  # C12: marca de perfil en cada una
    # Tarea 12: los grupos de la capa y el retiro de skills viven en el manifiesto de la capa, no en el núcleo
    assert not data.get("consolidate_groups")
    assert not data.get("retire_from_skills_dir") and not data.get("retire_blocked")
