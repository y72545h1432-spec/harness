"""Tarea 12 (C9): los adaptadores del núcleo son plantillas sin rutas del dueño y `deploy` une núcleo y capa.

Toda prueba que despliega usa un home y una capa de juguete en `tmp_path`: nunca el home real.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from harness.__main__ import main as cli_main
from harness.execution.paths import HarnessPaths
from harness.tools.deploy import (
    DeployError,
    MARKER_RE,
    TemplateError,
    deploy_code_root,
    deploy_targets_for,
    load_skill_plan,
    overlay_shadow_problems,
    render_file,
    rendered_key,
    template_files,
    template_values,
)
from harness.tools.settings_patch import render

REPO = Path(__file__).resolve().parents[1]
CORE_ADAPTERS = REPO / "adapters"


# --- el núcleo no nombra al dueño ---------------------------------------------------------------------------------


def test_core_skills_manifest_retires_nothing() -> None:
    raw = json.loads((REPO / "skills" / "manifest.json").read_text(encoding="utf-8"))
    assert not raw.get("retire_from_skills_dir") and not raw.get("retire_blocked")
    plan = load_skill_plan(REPO / "skills")
    assert plan.retire == () and plan.retire_blocked == {}


# --- plantillas -----------------------------------------------------------------------------------------------------

VALUES = template_values(home=Path("C:/h"), namespace="toy-ns", python="C:\\py\\python.exe", code_root=Path("C:/code"))


def test_template_files_cover_the_four_owner_files() -> None:
    names = {p.name for p in template_files(CORE_ADAPTERS)}
    assert {"antigravity-hooks.json", "antigravity-hooks-transicion.json", "claude-code-settings.json"} <= names
    assert "manifest.json" not in names
    assert not any(p.suffix == ".md" for p in template_files(CORE_ADAPTERS))  # ninguna regla es plantilla


@pytest.mark.parametrize("name", ["antigravity-hooks.json", "antigravity-hooks-transicion.json", "claude-code-settings.json"])
def test_every_core_template_renders_without_leftover_markers(name: str) -> None:
    out = render_file(CORE_ADAPTERS / name, VALUES).decode("utf-8")
    assert MARKER_RE.search(out) is None, MARKER_RE.search(out)
    if name.startswith("antigravity-hooks"):
        data = json.loads(out)
        assert list(data) == ["toy-ns"]  # la clave del plugin también se rellena
        assert "C:\\\\py\\\\python.exe" in out and "-X utf8 -P -m harness._hook_entry" in out
        assert "_hook_entry.py" not in out  # C5: como módulo, no por ruta


def test_driver_destinations_carry_the_namespace_marker() -> None:
    text = (CORE_ADAPTERS / "drivers" / "antigravity.json").read_text(encoding="utf-8")
    assert ".gemini/config/plugins/{namespace}/rules/AGENTS.md" in text


def test_render_fills_keys_and_values_and_strict_rejects_unknown() -> None:
    node = {"{namespace}": ["{home}/x", "{python} {code_root}"]}
    out = render(node, python="P", code_root="C", home="H", namespace="N", strict=True)
    assert out == {"N": ["H/x", "P C"]}
    with pytest.raises(TemplateError):
        render({"a": "{identificador}"}, python="P", code_root="C", home="H", namespace="N", strict=True)
    # sin `strict` (uso histórico de settings) lo desconocido queda tal cual
    assert render({"a": "{reason}"}, python="P", code_root="C") == {"a": "{reason}"}


def test_text_template_unknown_marker_raises(tmp_path: Path) -> None:
    f = tmp_path / "r.md"
    f.write_text("en {home} y {identificador}\n", encoding="utf-8")
    with pytest.raises(TemplateError, match="identificador"):
        render_file(f, VALUES)


def test_deploy_code_root_points_worktrees_to_the_main_checkout(tmp_path: Path) -> None:
    main = tmp_path / "main"
    main.mkdir()
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q", str(main)], check=True)
    (main / "f").write_text("x", encoding="utf-8")
    subprocess.run([*git, "-C", str(main), "add", "f"], check=True)
    subprocess.run([*git, "-C", str(main), "commit", "-qm", "x"], check=True)
    wt = tmp_path / "wt"
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", str(wt)], check=True)
    assert deploy_code_root(main).resolve() == main.resolve()
    assert deploy_code_root(wt).resolve() == main.resolve()


# --- unión núcleo + capa por la CLI, con home y capa de juguete -------------------------------------------------------

@pytest.fixture()
def toy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gemini" / "antigravity").mkdir(parents=True)  # Antigravity instalado (ronda 1: su señal propia)
    overlay = tmp_path / "overlay"
    (overlay / "adapters").mkdir(parents=True)
    (overlay / "compiled").mkdir()
    (overlay / "compiled" / "AGENTS.md").write_text("compilado\n", encoding="utf-8")
    (overlay / "overlay.toml").write_text('[deploy]\nnamespace = "toy-ns"\n', encoding="utf-8")
    state = tmp_path / "state"
    monkeypatch.setenv("HARNESS_OVERLAY", str(overlay))
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(state))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    return home, overlay, state


def _manifest(overlay: Path, entries: list[dict]) -> None:
    (overlay / "adapters" / "manifest.json").write_text(json.dumps(entries), encoding="utf-8")


def _files(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()) if root.exists() else []


def test_union_deploys_core_and_overlay_and_renders_only_templates(toy, capsys) -> None:
    home, overlay, state = toy
    (overlay / "adapters" / "rules.md").write_text("regla con {llaves} que no es plantilla\n", encoding="utf-8")
    (overlay / "adapters" / "tpl.md").write_text("ns={namespace} home={home}\n", encoding="utf-8")
    _manifest(overlay, [
        {"name": "rules.md", "source": "rules.md", "destination_rel_home": ".toy/{namespace}/rules.md"},
        {"name": "tpl.md", "source": "tpl.md", "destination_rel_home": ".toy/tpl.md", "template": True},
    ])
    assert cli_main(["deploy", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    assert "missing_source" not in out
    assert (home / ".toy" / "toy-ns" / "rules.md").read_bytes() == (overlay / "adapters" / "rules.md").read_bytes()
    assert (home / ".toy" / "tpl.md").read_text(encoding="utf-8") == f"ns=toy-ns home={home}\n"
    assert (home / ".gemini" / "config" / "plugins" / "toy-ns" / "rules" / "AGENTS.md").read_text(encoding="utf-8") == "compilado\n"
    assert (home / ".claude" / "agents" / "worker-worktree.md").is_file()
    rendered = state / "rendered" / rendered_key(REPO)  # ronda 1: una carpeta por checkout
    assert (rendered / "overlay" / "tpl.md").is_file()
    assert not (rendered / "overlay" / "rules.md").exists()
    assert cli_main(["deploy", "--dry-run", "--home", str(home)]) == 0
    assert "drifted" not in capsys.readouterr().out


def test_unknown_marker_exits_1_and_writes_nothing(toy, capsys) -> None:
    home, overlay, state = toy
    (overlay / "adapters" / "tpl.md").write_text("x {identificador}\n", encoding="utf-8")
    _manifest(overlay, [{"name": "tpl.md", "source": "tpl.md", "destination_rel_home": ".toy/tpl.md", "template": True}])
    assert cli_main(["deploy", "--home", str(home)]) == 1
    assert "identificador" in capsys.readouterr().err
    assert _files(home) == [] and _files(state / "rendered") == []


@pytest.mark.parametrize(
    "entry",
    [
        {"name": "worker-worktree.md", "source": "mine.md", "destination_rel_home": ".toy/a.md"},
        {"name": "mine", "source": "agents/worker-worktree.md", "destination_rel_home": ".toy/a.md"},
        {"name": "mine", "source": "mine.md", "destination_rel_home": ".claude/agents/worker-worktree.md"},
        {"name": "mine", "source": "mine.md", "destination_rel_home": ".gemini/config/plugins/{namespace}/rules/AGENTS.md"},
    ],
    ids=["name", "source", "destination", "namespaced-destination"],
)
def test_overlay_shadow_exits_1_and_writes_nothing(toy, capsys, entry: dict) -> None:
    home, overlay, state = toy
    (overlay / "adapters" / "mine.md").write_text("mía\n", encoding="utf-8")
    (overlay / "adapters" / "agents").mkdir()
    (overlay / "adapters" / "agents" / "worker-worktree.md").write_text("mía\n", encoding="utf-8")
    _manifest(overlay, [entry])
    assert cli_main(["deploy", "--home", str(home)]) == 1
    assert "is already in the core" in capsys.readouterr().err
    assert _files(home) == [] and _files(state / "rendered") == []


@pytest.mark.parametrize(
    "entry",
    [
        {"name": "AGENTS.md", "source": "x.md", "destination_rel_home": ".toy/x.md"},
        {"name": "x", "source": "AGENTS.md", "destination_rel_home": ".toy/x.md"},
    ],
    ids=["name", "source"],
)
def test_overlay_agents_md_entry_is_an_error(toy, capsys, entry: dict) -> None:
    home, overlay, _ = toy
    (overlay / "adapters" / "x.md").write_text("x\n", encoding="utf-8")
    _manifest(overlay, [entry])
    assert cli_main(["deploy", "--home", str(home)]) == 1
    assert "AGENTS.md" in capsys.readouterr().err
    assert _files(home) == []


def test_shadow_check_is_reusable_without_deploying(tmp_path: Path) -> None:
    ov = tmp_path / "ov"
    ov.mkdir()
    (ov / "manifest.json").write_text(json.dumps([
        {"name": "worker-worktree.md", "source": "w.md", "destination_rel_home": ".x/w.md"},
        {"name": "ok", "source": "ok.md", "destination_rel_home": ".x/ok.md"},
    ]), encoding="utf-8")
    problems = overlay_shadow_problems(CORE_ADAPTERS, ov, namespace="harness")
    assert len(problems) == 1 and "worker-worktree.md" in problems[0]
    assert overlay_shadow_problems(CORE_ADAPTERS, None, namespace="harness") == []


def test_deploy_targets_for_raises_before_writing(tmp_path: Path) -> None:
    ov = tmp_path / "ov"
    (ov / "adapters").mkdir(parents=True)
    (ov / "overlay.toml").write_text("", encoding="utf-8")
    (ov / "adapters" / "manifest.json").write_text(json.dumps(
        [{"name": "x", "source": "AGENTS.md", "destination_rel_home": ".x"}]), encoding="utf-8")
    paths = HarnessPaths(REPO, tmp_path / "s", tmp_path / "m", tmp_path / "d", overlay_root=ov)
    with pytest.raises(DeployError):
        deploy_targets_for(paths, tmp_path / "home")
    assert not (tmp_path / "s").exists()


# --- skills: unión núcleo + capa ------------------------------------------------------------------------------------

def test_skill_union_with_a_repeated_name_is_an_error(tmp_path: Path) -> None:
    ov = tmp_path / "skills"
    ov.mkdir()
    (ov / "manifest.json").write_text(json.dumps({"keep_core": ["verify-change"]}), encoding="utf-8")
    with pytest.raises(DeployError, match="verify-change"):
        load_skill_plan(REPO / "skills", ov)


def test_skill_union_takes_retire_and_canon_from_the_overlay(tmp_path: Path) -> None:
    ov = tmp_path / "skills"
    (ov / "mine").mkdir(parents=True)
    (ov / "mine" / "SKILL.md").write_text("---\nname: mine\n---\n", encoding="utf-8")
    (ov / "manifest.json").write_text(json.dumps({
        "consolidate_groups": {"mine": ["a"]},
        "retire_from_skills_dir": ["old", "kept"],
        "retire_blocked": {"kept": "motivo"},
    }), encoding="utf-8")
    plan = load_skill_plan(REPO / "skills", ov)
    assert "mine" in plan.names and "verify-change" in plan.names
    assert plan.retire == ("old",) and plan.retire_blocked == {"kept": "motivo"}
    assert plan.canon["mine"] == ov


def test_cli_deploy_with_a_repeated_skill_exits_1_and_writes_nothing(toy, capsys) -> None:
    home, overlay, state = toy
    (overlay / "skills").mkdir()
    (overlay / "skills" / "manifest.json").write_text(json.dumps({"keep_core": ["verify-change"]}), encoding="utf-8")
    assert cli_main(["deploy", "--home", str(home)]) == 1
    assert "verify-change" in capsys.readouterr().err
    assert _files(home) == [] and _files(state / "rendered") == []
