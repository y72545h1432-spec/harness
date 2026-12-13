"""Despliegue de skills: canon del repo -> carpeta de skills instalada (carpetas temporales)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.tools.deploy import (
    DeployError,
    check_retire,
    check_skills,
    deploy_skills,
    load_skill_plan,
    retire_skills,
)


def _mk(root: Path, name: str, body: str, extra: dict[str, str] | None = None) -> None:
    (root / name).mkdir(parents=True, exist_ok=True)
    (root / name / "SKILL.md").write_bytes(body.encode("utf-8"))
    for rel, text in (extra or {}).items():
        (root / name / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / name / rel).write_text(text, encoding="utf-8")


def _manifest(canon: Path, **extra: object) -> None:
    data = {
        # C12: cada skill del núcleo lleva su marca de perfil; un grupo de consolidate_groups también
        "keep_core": [{"name": n, "profiles": ["general", "projects"]}
                      for n in ("a-sync", "b-drift", "c-missing", "d-stub", "e-group")],
        "consolidate_groups": {"e-group": ["x"]},
        "retire_from_skills_dir": ["old-one", "gone", "kept-plugin"],
        "stub_skills": ["d-stub"],
        "retire_blocked": {"kept-plugin": "es la fuente de un plugin"},
    }
    data.update(extra)
    (canon / "manifest.json").write_text(json.dumps(data), encoding="utf-8")


def _setup(tmp_path: Path):
    canon, inst, bkp = tmp_path / "canon", tmp_path / "inst", tmp_path / "bkp"
    for d in (canon, inst):
        d.mkdir()
    _manifest(canon)
    _mk(canon, "a-sync", "igual\n")
    _mk(inst, "a-sync", "igual\r\n")  # solo cambia el fin de línea: no es deriva
    _mk(canon, "b-drift", "nuevo canon\n")
    _mk(inst, "b-drift", "viejo instalado\n", {"trigger-set.md": "extra local"})
    _mk(canon, "c-missing", "solo en canon\n", {"references/r.md": "ref"})
    _mk(canon, "d-stub", "stub\n")
    _mk(canon, "e-group", "grupo\n")
    _mk(inst, "old-one", "a retirar\n")
    _mk(inst, "kept-plugin", "fuente de plugin\n")
    return canon, inst, bkp


def test_check_skills_states(tmp_path: Path) -> None:
    canon, inst, _ = _setup(tmp_path)
    got = {s.name: s.state for s in check_skills(canon, inst, load_skill_plan(canon))}
    assert got == {
        "a-sync": "in_sync",
        "b-drift": "drifted",
        "c-missing": "missing",
        "d-stub": "stub_skipped",
        "e-group": "missing",
    }


def test_check_skills_does_not_write(tmp_path: Path) -> None:
    canon, inst, _ = _setup(tmp_path)
    before = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*"))
    check_skills(canon, inst, load_skill_plan(canon))
    check_retire(inst, load_skill_plan(canon))
    assert before == sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*"))


def test_deploy_backs_up_before_overwriting_and_copies(tmp_path: Path) -> None:
    canon, inst, bkp = _setup(tmp_path)
    after = deploy_skills(canon, inst, load_skill_plan(canon), backup_dir=bkp)
    assert (bkp / "overwritten" / "b-drift" / "SKILL.md").read_text(encoding="utf-8") == "viejo instalado\n"
    assert (bkp / "overwritten" / "b-drift" / "trigger-set.md").is_file()
    assert (inst / "b-drift" / "SKILL.md").read_text(encoding="utf-8") == "nuevo canon\n"
    assert (inst / "c-missing" / "references" / "r.md").read_text(encoding="utf-8") == "ref"
    assert not (bkp / "overwritten" / "c-missing").exists()  # nada que respaldar
    assert not (inst / "d-stub").exists()  # un stub no se instala jamás
    assert {s.name: s.state for s in after}["b-drift"] == "in_sync"
    assert {s.name: s.state for s in after}["d-stub"] == "stub_skipped"


def test_deploy_leaves_in_sync_skill_untouched(tmp_path: Path) -> None:
    canon, inst, bkp = _setup(tmp_path)
    deploy_skills(canon, inst, load_skill_plan(canon), backup_dir=bkp)
    assert (inst / "a-sync" / "SKILL.md").read_bytes() == b"igual\r\n"
    assert not (bkp / "overwritten" / "a-sync").exists()


def test_retire_moves_and_never_deletes(tmp_path: Path) -> None:
    canon, inst, bkp = _setup(tmp_path)
    rows = {n: s for n, s, _ in retire_skills(inst, load_skill_plan(canon), backup_dir=bkp)}
    assert rows == {"old-one": "retire", "gone": "already_absent", "kept-plugin": "blocked"}
    assert not (inst / "old-one").exists()
    assert (bkp / "retired" / "old-one" / "SKILL.md").read_text(encoding="utf-8") == "a retirar\n"
    assert (inst / "kept-plugin" / "SKILL.md").is_file()  # bloqueada: no se mueve


def test_plan_reads_manifest_names(tmp_path: Path) -> None:
    canon, _, _ = _setup(tmp_path)
    plan = load_skill_plan(canon)
    assert plan.names == ("a-sync", "b-drift", "c-missing", "d-stub", "e-group")
    assert plan.retire == ("old-one", "gone")
    assert plan.retire_blocked == {"kept-plugin": "es la fuente de un plugin"}


# ---------------------------------------------------------------- lo propio de una skill del núcleo, en la capa

def _overlay_with_addition(tmp_path: Path, skill: str, files: dict[str, str]) -> Path:
    ov = tmp_path / "ov_skills"
    ov.mkdir()
    (ov / "manifest.json").write_text(json.dumps({"keep_core": []}), encoding="utf-8")
    for rel, text in files.items():
        p = ov / "additions" / skill / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return ov


def test_an_addition_of_the_layer_lands_inside_the_core_skill(tmp_path: Path) -> None:
    """La capa añade ficheros a una skill del núcleo sin copiarla entera: se instalan junto a los del núcleo, cuentan en
    la deriva y no cambian ninguna otra skill."""
    canon, inst, bkp = _setup(tmp_path)
    ov = _overlay_with_addition(tmp_path, "c-missing", {"local.md": "my projects\n"})
    plan = load_skill_plan(canon, ov)
    assert plan.additions == {"c-missing": ov / "additions" / "c-missing"}
    after = {s.name: s.state for s in deploy_skills(canon, inst, plan, backup_dir=bkp)}
    assert after["c-missing"] == "in_sync"
    assert (inst / "c-missing" / "local.md").read_text(encoding="utf-8") == "my projects\n"
    assert (inst / "c-missing" / "SKILL.md").read_text(encoding="utf-8") == "solo en canon\n"
    (inst / "c-missing" / "local.md").write_text("changed by hand\n", encoding="utf-8")
    assert {s.name: s.state for s in check_skills(canon, inst, plan)}["c-missing"] == "drifted"


def test_an_addition_cannot_replace_a_file_of_the_core(tmp_path: Path) -> None:
    canon, _, _ = _setup(tmp_path)
    ov = _overlay_with_addition(tmp_path, "c-missing", {"references/r.md": "mine"})
    with pytest.raises(DeployError, match="c-missing/references/r.md"):
        load_skill_plan(canon, ov)


def test_an_addition_for_a_skill_that_is_not_in_the_core_is_an_error(tmp_path: Path) -> None:
    canon, _, _ = _setup(tmp_path)
    ov = _overlay_with_addition(tmp_path, "no-such-skill", {"local.md": "x"})
    with pytest.raises(DeployError, match="no-such-skill"):
        load_skill_plan(canon, ov)


def test_an_addition_of_a_skill_outside_the_profile_is_not_installed(tmp_path: Path) -> None:
    canon, inst, bkp = _setup(tmp_path)
    data = json.loads((canon / "manifest.json").read_text(encoding="utf-8"))
    data["keep_core"] = [e if e["name"] != "c-missing" else {"name": "c-missing", "profiles": ["projects"]}
                         for e in data["keep_core"]]
    (canon / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
    ov = _overlay_with_addition(tmp_path, "c-missing", {"local.md": "x"})
    plan = load_skill_plan(canon, ov, profile="general")
    assert "c-missing" not in plan.names and plan.additions == {}
    deploy_skills(canon, inst, plan, backup_dir=bkp)
    assert not (inst / "c-missing").exists()


def test_install_writes_the_addition_with_the_skill(tmp_path: Path) -> None:
    """`install` escribe fichero a fichero (y `uninstall` los quita igual): el añadido es uno más de la skill."""
    from harness.tools.install import _skill_targets

    canon, inst, _ = _setup(tmp_path)
    ov = _overlay_with_addition(tmp_path, "c-missing", {"local.md": "my projects\n"})
    out: list[str] = []
    targets = {t.name: t for t in _skill_targets(load_skill_plan(canon, ov), canon, inst, out)}
    assert targets["skill c-missing/local.md"].destination == inst / "c-missing" / "local.md"
    assert targets["skill c-missing/local.md"].source == ov / "additions" / "c-missing" / "local.md"
    assert "skill c-missing/SKILL.md" in targets and out == []
