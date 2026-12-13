"""Marcas de perfil en las skills (Tarea 15A, Q6, C12).

`keep_core` del núcleo es una lista de `{name, profiles}`; el núcleo trae solo las skills de Q6. `deploy` despliega
las del núcleo del perfil activo más todas las de la capa, que no llevan `profiles`. El perfil `projects` se prueba
con un home de juguete (`~/.harness/config.toml` en `tmp_path`), nunca el real."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.__main__ import main as cli_main
from harness.tools.deploy import DeployError, load_skill_plan

REPO = Path(__file__).resolve().parents[1]
Q6 = {"verify-change", "write-agent-instructions", "orchestrate-lead-session", "design-large-feature",
      "find-professional-practice", "review-security", "optimize-system", "recombine-parts"}  # + PR 9 y PR 10
BOTH = ["general", "projects"]


def _skill(root: Path, name: str) -> None:
    (root / name).mkdir(parents=True, exist_ok=True)
    (root / name / "SKILL.md").write_text(f"---\nname: {name}\n---\n", encoding="utf-8")


def _canon(tmp_path: Path, keep_core: list, **extra) -> Path:
    canon = tmp_path / "canon"
    canon.mkdir(parents=True, exist_ok=True)
    for entry in keep_core:
        _skill(canon, entry["name"] if isinstance(entry, dict) else entry)
    (canon / "manifest.json").write_text(json.dumps({"keep_core": keep_core, **extra}), encoding="utf-8")
    return canon


def test_core_manifest_has_only_the_q6_skills_with_profiles() -> None:
    data = json.loads((REPO / "skills" / "manifest.json").read_text(encoding="utf-8"))
    entries = data["keep_core"]
    assert all(isinstance(e, dict) and set(e) == {"name", "profiles"} for e in entries)
    assert {e["name"] for e in entries} == Q6
    assert all(e["profiles"] in (BOTH, ["projects"]) for e in entries)
    assert not data.get("stub_skills")  # `adversarial-invariants` es un stub: no entra en el núcleo
    dirs = {p.name for p in (REPO / "skills").iterdir() if p.is_dir()}
    assert dirs == Q6


def test_plan_returns_the_marked_list_and_filters_by_profile(tmp_path: Path) -> None:
    canon = _canon(tmp_path, [{"name": "both", "profiles": BOTH}, {"name": "team", "profiles": ["projects"]}])
    full = load_skill_plan(canon)
    assert full.keep_core == (("both", ("general", "projects")), ("team", ("projects",)))
    assert full.names == ("both", "team")
    assert load_skill_plan(canon, profile="general").names == ("both",)
    assert load_skill_plan(canon, profile="projects").names == ("both", "team")
    assert load_skill_plan(canon, profile="general").keep_core == full.keep_core


@pytest.mark.parametrize("bad", ["plain-name", {"name": "x"}, {"name": "x", "profiles": ["general"]},
                                 {"name": "x", "profiles": []}, {"name": "x", "profiles": "projects"}])
def test_unmarked_core_skill_is_a_deploy_error(tmp_path: Path, bad) -> None:
    canon = _canon(tmp_path, [bad])
    with pytest.raises(DeployError, match="plain-name|'x'"):
        load_skill_plan(canon)


def test_core_consolidate_group_without_mark_is_an_error(tmp_path: Path) -> None:
    canon = _canon(tmp_path, [{"name": "a", "profiles": BOTH}], consolidate_groups={"grp": ["a"]})
    with pytest.raises(DeployError, match="grp"):
        load_skill_plan(canon)


def test_overlay_skills_are_never_filtered_and_carry_no_profiles(tmp_path: Path) -> None:
    canon = _canon(tmp_path, [{"name": "team", "profiles": ["projects"]}])
    ov = tmp_path / "ov"
    ov.mkdir()
    _skill(ov, "mine")
    (ov / "manifest.json").write_text(json.dumps({"keep_core": ["mine"]}), encoding="utf-8")
    assert load_skill_plan(canon, ov, profile="general").names == ("mine",)
    assert load_skill_plan(canon, ov, profile="projects").names == ("team", "mine")
    (ov / "manifest.json").write_text(json.dumps({"keep_core": [{"name": "mine", "profiles": BOTH}]}),
                                      encoding="utf-8")
    with pytest.raises(DeployError, match="mine"):
        load_skill_plan(canon, ov)


@pytest.fixture()
def toy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Home y estado de juguete, sin capa; `profile` se escribe en `<home>/.harness/config.toml`."""
    home = tmp_path / "home"
    (home / ".harness").mkdir(parents=True)
    monkeypatch.setenv("HARNESS_OVERLAY", "none")
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))

    def _set(profile: str | None) -> Path:
        cfg = home / ".harness" / "config.toml"
        if profile is None:
            cfg.unlink(missing_ok=True)
        else:
            cfg.write_text(f'[harness]\nprofile = "{profile}"\n', encoding="utf-8")
        return home

    return _set


@pytest.mark.parametrize("profile", [None, "general", "projects"])
def test_cli_deploy_filters_core_skills_by_profile(toy, capsys, profile) -> None:
    home = toy(profile)
    assert cli_main(["deploy", "--dry-run", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    shown = {line.split("skill ", 1)[1].split(":", 1)[0] for line in out.splitlines() if "] skill " in line}
    marks = {e["name"]: e["profiles"] for e in json.loads((REPO / "skills" / "manifest.json").read_text(
        encoding="utf-8"))["keep_core"]}
    want = {n for n, p in marks.items() if (profile or "general") in p}
    assert shown == want
    assert not (home / ".claude").exists()  # `--dry-run` no escribe


# --- el MCP busca en la unión desplegada (ronda 1, I2) ----------------------------------------------------------------

def _search_paths(tmp_path: Path, profile: str):
    from harness.execution.paths import HarnessPaths

    ov = tmp_path / "overlay"
    (ov / "skills").mkdir(parents=True)
    (ov / "overlay.toml").write_text("", encoding="utf-8")
    (ov / "skills" / "toy-release").mkdir()
    (ov / "skills" / "toy-release" / "SKILL.md").write_text(
        "---\nname: toy-release\ndescription: Package and ship a desktop release\n---\nbody\n", encoding="utf-8")
    (ov / "skills" / "manifest.json").write_text(json.dumps({"keep_core": ["toy-release"]}), encoding="utf-8")
    return HarnessPaths(REPO, tmp_path / "s", tmp_path / "m", tmp_path / "d", overlay_root=ov, profile=profile)


@pytest.mark.parametrize("profile", ["general", "projects"])
def test_mcp_skills_search_uses_the_deployed_union(tmp_path: Path, profile: str) -> None:
    from harness.__main__ import _skills_search_result

    paths = _search_paths(tmp_path, profile)
    found = [s["name"] for s in _skills_search_result(paths, "release", limit=10)["skills"]]
    assert "toy-release" in found  # las de la capa entran siempre
    orch = [s["name"] for s in _skills_search_result(paths, "orchestrate", limit=10)["skills"]]
    assert ("orchestrate-lead-session" in orch) == (profile == "projects")
