"""Tarea 16 (C12): `doctor` `profile_consistent` compara el perfil de la config, el del `manifest.json` compilado y
las piezas de la base desplegadas (skills del núcleo en `~/.claude/skills` y reglas del `AGENTS.md` compilado).

Cada prueba monta un HOME de juguete (`~/.harness/config.toml`) y un `state_root` propio, sin capa: lo compilado cae
en `<state_root>/compiled`, nunca en la máquina."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.execution.paths import resolve_paths
from harness.governance.policy import compile_policy
from harness.observability import doctor
from harness.tools.deploy import load_skill_plan

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def toy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home = tmp_path / "home"
    (home / ".harness").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HARNESS_OVERLAY", "none")
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    return home


def _config(home: Path, profile: str) -> None:
    (home / ".harness" / "config.toml").write_text(f'[harness]\nprofile = "{profile}"\n', encoding="utf-8")


def _compile(profile: str, *, agents_md: bool = True) -> None:
    paths = resolve_paths(REPO)
    compile_policy(paths.decision_layers(), paths.compiled_dir(), profile=profile,
                   agents_md_path=paths.agents_md_out() if agents_md else None)


def _core_skills(profile: str) -> list[str]:
    return list(load_skill_plan(REPO / "skills", profile=profile).names)


def _deploy_skills(home: Path, names: list[str]) -> None:
    for name in names:
        d = home / ".claude" / "skills" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(f"---\nname: {name}\n---\n", encoding="utf-8")


def _check():
    return doctor.CHECKS["profile_consistent"].run(resolve_paths(REPO))


def _setup(home: Path, *, config: str, compiled: str, skills: str) -> None:
    _config(home, config)
    _compile(compiled)
    _deploy_skills(home, _core_skills(skills))


@pytest.mark.parametrize("profile", ["general", "projects"])
def test_todo_coincide_sale_verde(toy, profile):
    _setup(toy, config=profile, compiled=profile, skills=profile)
    _deploy_skills(toy, ["my-own-skill"])  # una skill ajena (o de la capa) no cuenta: no lleva perfil
    r = _check()
    assert r.ok and not r.warn, r.detail
    assert profile in r.detail


def test_registro_nucleo_no_opcional_y_fuera_de_ci():
    spec = doctor.CHECKS["profile_consistent"]
    assert not spec.optional and spec.machine  # lee ~/.claude/skills: lo desplegado en el home
    assert "profile_consistent" in {s.name for s in doctor.select_checks()}
    assert "profile_consistent" not in {s.name for s in doctor.select_checks(ci=True)}


def test_config_projects_y_compilado_general_sale_rojo(toy):
    _setup(toy, config="projects", compiled="general", skills="general")
    r = _check()
    assert not r.ok
    assert "projects" in r.detail and "general" in r.detail
    assert "policy compile" in r.detail and "install --profile" in r.detail


def test_config_general_y_compilado_projects_sale_rojo(toy):
    _setup(toy, config="general", compiled="projects", skills="projects")
    r = _check()
    assert not r.ok
    assert "manifest" in r.detail and "uninstall" in r.detail


def test_skill_desplegada_que_no_es_del_perfil_sale_roja(toy):
    extra = sorted(set(_core_skills("projects")) - set(_core_skills("general")))
    assert extra, "la base debe tener alguna skill solo de projects para esta prueba"
    _setup(toy, config="general", compiled="general", skills="general")
    _deploy_skills(toy, extra[:1])
    r = _check()
    assert not r.ok and extra[0] in r.detail, r.detail
    assert "uninstall" in r.detail


def test_falta_una_skill_del_perfil_sale_roja(toy):
    _setup(toy, config="projects", compiled="projects", skills="projects")
    gone = _core_skills("projects")[0]
    (toy / ".claude" / "skills" / gone / "SKILL.md").unlink()
    (toy / ".claude" / "skills" / gone).rmdir()
    r = _check()
    assert not r.ok and gone in r.detail, r.detail


def test_reglas_de_otro_perfil_en_el_agents_md_compilado_salen_rojas(toy):
    # AGENTS.md de `projects` y después un manifiesto de `general` sin AGENTS.md: el compilado quedó a medias.
    _config(toy, "general")
    _compile("projects")
    _compile("general", agents_md=False)
    _deploy_skills(toy, _core_skills("general"))
    r = _check()
    assert not r.ok and "AGENTS.md" in r.detail, r.detail
    assert "BASE-006" in r.detail  # `rule.17` (Clean git) es solo de projects


def test_faltan_reglas_del_perfil_en_el_agents_md_compilado_sale_rojo(toy):
    _config(toy, "projects")
    _compile("general")
    _compile("projects", agents_md=False)
    _deploy_skills(toy, _core_skills("projects"))
    r = _check()
    assert not r.ok and "AGENTS.md" in r.detail and "BASE-006" in r.detail, r.detail


def test_manifest_sin_perfil_sale_rojo(toy):
    _setup(toy, config="general", compiled="general", skills="general")
    manifest = resolve_paths(REPO).compiled_dir() / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    del data["profile"]
    manifest.write_text(json.dumps(data), encoding="utf-8")
    r = _check()
    assert not r.ok and "profile" in r.detail


def test_sin_nada_compilado_avisa_sin_rojo_doble(toy):
    # Sin compilado no hay perfil desplegado que comparar (como `install`: sin compilado no hay conflicto) y
    # `agents_md_budget` ya sale rojo por la política sin compilar: aquí AVISO, no un segundo rojo.
    _config(toy, "general")
    _deploy_skills(toy, _core_skills("general"))
    r = _check()
    assert r.ok and r.warn, r.detail
    assert "compil" in r.detail


def test_sin_nada_compilado_las_skills_siguen_contando(toy):
    _config(toy, "general")
    _deploy_skills(toy, _core_skills("projects"))
    r = _check()
    assert not r.ok, r.detail
