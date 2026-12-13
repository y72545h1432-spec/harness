"""Marcas de perfil en las guardas (Tarea 15A, C12).

Toda guarda de la base lleva `profiles`; las siempre activas no pueden llevarla; las de capa no la piden ni se
filtran. El hook registra solo las de la base del perfil activo, más las siempre activas y las de capa. El perfil
`projects` se prueba con un home de juguete (`~/.harness/config.toml` en `tmp_path`), nunca el real."""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

import pytest

from harness.governance.guards import ALWAYS_ON_GUARDS, build_default_registry
from harness.governance.registry import GuardRegistry, GuardSpec
from harness.tools.events import DecisionKind, EventType, GuardDecision

BOTH = ("general", "projects")


def _spec(gid: str, **kw) -> GuardSpec:
    return GuardSpec(id=gid, sim_id="SIM-T", events=(EventType.PRE_TOOL,),
                     fn=lambda e: GuardDecision(gid, DecisionKind.ALLOW), **kw)


def _full_registry(tmp_path: Path, profile: str | None = None) -> GuardRegistry:
    return build_default_registry(
        compiled_policy_dir=tmp_path / "compiled", state_root=tmp_path / "state",
        enable_ola2_guards=True, enable_resilience_guards=True, owner_vetos_path=tmp_path / "vetos.json",
        profile=profile,
    )


@pytest.mark.parametrize("bad", [None, (), ("general",), ("projects", "otro"), "projects"])
def test_unmarked_guard_fails(bad) -> None:
    reg = GuardRegistry()
    kw = {} if bad is None else {"profiles": bad}
    with pytest.raises(ValueError, match="sin_marca"):
        reg.register(_spec("sin_marca", **kw))
    assert reg.list_guards() == []


def test_always_on_unmarkable() -> None:
    reg = GuardRegistry()
    with pytest.raises(ValueError, match="siempre_activa"):
        reg.register(_spec("siempre_activa", always_on=True, profiles=BOTH))
    reg.register(_spec("siempre_activa", always_on=True))
    assert reg.is_always_on("siempre_activa")


def test_always_on_set_is_the_closed_list_of_c12(tmp_path: Path) -> None:
    reg = _full_registry(tmp_path)
    always = {g.id for g in reg.list_guards() if g.always_on}
    assert always == set(ALWAYS_ON_GUARDS) == {
        "credentials_guard", "secrets_scan_guard", "confirm_guard", "permissions_guard", "prefix_door_guard",
        "harness_self_guard",  # Tarea 20: autoprotección del paquete (C12)
    }
    for g in reg.list_guards():
        assert reg.is_base(g.id)
        assert (g.profiles is None) == g.always_on, g.id


def test_layer_guards_need_no_mark_and_are_never_filtered() -> None:
    for profile in ("general", "projects"):
        reg = GuardRegistry(profile=profile)
        reg.register(_spec("de_capa"), origin="layer")
        reg.register(_spec("de_capa_marcada", profiles=("projects",)), origin="layer")
        assert {g.id for g in reg.list_guards()} == {"de_capa", "de_capa_marcada"}


def test_registry_filters_base_guards_by_profile() -> None:
    reg = GuardRegistry(profile="general")
    reg.register(_spec("equipo", profiles=("projects",)))
    reg.register(_spec("ambos", profiles=BOTH))
    reg.register(_spec("siempre", always_on=True))
    assert {g.id for g in reg.list_guards()} == {"ambos", "siempre"}
    assert reg.skipped_for_profile() == ("equipo",)
    with pytest.raises(ValueError, match="equipo"):  # la marca se valida aunque el perfil la deje fuera
        reg.register(_spec("equipo", profiles=("projects",)))


def test_default_registry_by_profile(tmp_path: Path) -> None:
    full = {g.id: g for g in _full_registry(tmp_path).list_guards()}
    team = {gid for gid, g in full.items() if g.profiles == ("projects",)}
    assert "unfold_prompt_guard" in team
    general = {g.id for g in _full_registry(tmp_path, "general").list_guards()}
    projects = {g.id for g in _full_registry(tmp_path, "projects").list_guards()}
    assert projects == set(full)
    assert general == set(full) - team
    assert set(ALWAYS_ON_GUARDS) <= general


# --- el hook ---------------------------------------------------------------------------------------------------------

_PLUGIN_SRC = '''
from harness.governance.registry import GuardSpec
from harness.tools.events import DecisionKind, EventType, GuardDecision


def register(registry, ctx):
    registry.register(GuardSpec(id="{gid}", sim_id="SIM-T", events=(EventType.PRE_TOOL,),
                                fn=lambda e: GuardDecision("{gid}", DecisionKind.ALLOW)))
'''


@pytest.fixture()
def clean_imports():
    path_before = list(sys.path)
    mods_before = set(sys.modules)
    yield
    sys.path[:] = path_before
    for name in set(sys.modules) - mods_before:
        sys.modules.pop(name, None)


def _toy_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, profile: str | None) -> tuple[Path, str]:
    """Home de juguete (con `config.toml` si hay perfil), capa de juguete con un plugin y estado en `tmp_path`."""
    home = tmp_path / "home"
    (home / ".harness").mkdir(parents=True)
    if profile is not None:
        (home / ".harness" / "config.toml").write_text(f'[harness]\nprofile = "{profile}"\n', encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    pkg = f"tplug_{uuid.uuid4().hex[:8]}"
    ov = tmp_path / "overlay"
    (ov / "plugins" / pkg).mkdir(parents=True)
    (ov / "plugins" / pkg / "__init__.py").write_text("", encoding="utf-8")
    (ov / "plugins" / pkg / "plugin.py").write_text(_PLUGIN_SRC.format(gid=f"{pkg}_guard"), encoding="utf-8")
    ws = tmp_path / "ws"
    ws.mkdir()
    (ov / "overlay.toml").write_text(
        f'[[plugins]]\nname = "{pkg}"\nentry = "plugins/{pkg}/plugin.py:register"\n'
        f"workspaces = [{json.dumps(str(ws))}]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("HARNESS_OVERLAY", str(ov))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    return ws, f"{pkg}_guard"


@pytest.mark.parametrize("profile", [None, "general", "projects"])
def test_hook_registers_only_the_active_profile(tmp_path, monkeypatch, clean_imports, profile) -> None:
    from harness.execution.paths import resolve_paths
    from harness.governance.owner import OwnerStore
    from harness.hook_cli import _registry_for_payload

    ws, layer_gid = _toy_world(tmp_path, monkeypatch, profile)
    paths = resolve_paths()
    assert paths.profile == (profile or "general")
    payload = {"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": str(ws)}
    reg = _registry_for_payload(payload, paths, OwnerStore(paths.state_root / "owner"),
                                vetos_path=tmp_path / "vetos.json")
    ids = {g.id for g in reg.list_guards()}
    assert set(ALWAYS_ON_GUARDS) <= ids
    assert layer_gid in ids and not reg.is_base(layer_gid)
    if paths.profile == "general":
        assert "unfold_prompt_guard" not in ids
        assert "unfold_prompt_guard" in reg.skipped_for_profile()
    else:
        assert "unfold_prompt_guard" in ids


# --- las mediciones miden todas las guardas de la base, no el perfil de la máquina (ronda 1, I1) ------------------

def _team_guards(tmp_path: Path) -> set[str]:
    return {g.id for g in _full_registry(tmp_path).list_guards() if g.profiles == ("projects",)}


def _general_machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Máquina en `general`: home de juguete sin config y sin capa."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("HARNESS_OVERLAY", "none")
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    from harness.execution.paths import resolve_paths

    assert resolve_paths().profile == "general"


def test_fp_coverage_lists_projects_only_guards_in_general(tmp_path, monkeypatch) -> None:
    from harness.__main__ import _fp_coverage

    _general_machine(tmp_path, monkeypatch)
    team = _team_guards(tmp_path)
    assert team and team <= set(_fp_coverage())


def test_conformance_measures_projects_only_guards_in_general(tmp_path, monkeypatch) -> None:
    from harness.__main__ import _conformance_decide
    from harness.verification import conformance as cf

    _general_machine(tmp_path, monkeypatch)
    repo = Path(__file__).resolve().parents[1]
    case = next(c for c in cf.load_cases(repo, "intent") if c["id"] == "INT-006")
    decision, fired = _conformance_decide(cf.materialize)(case)
    assert decision == case["expected"] and "unfold_prompt_guard" in fired


def test_fp_bank_evaluates_projects_only_guards_in_general(tmp_path, monkeypatch) -> None:
    from harness.__main__ import _fp_bank_decide
    from harness.verification import fp_measure as fm

    _general_machine(tmp_path, monkeypatch)
    repo = Path(__file__).resolve().parents[1]
    case = next(c for c in fm.load_bank(repo) if c["id"] == "FPB-PROMPT-001")
    rows = _fp_bank_decide()(case)
    assert "unfold_prompt_guard" in {r["guard_id"] for r in rows}
