"""Tarea 5 (C9): el `AGENTS.md` que despliega `deploy` es el compilado (`agents_md_out()`), no uno del árbol."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.__main__ import main as cli_main
from harness.execution.paths import resolve_paths
from harness.hook_cli import _load_adapter_targets
from harness.tools.deploy import load_deploy_targets

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def tmp_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("HARNESS_OVERLAY", raising=False)
    return home


def test_agents_md_is_not_in_the_core_tree() -> None:
    assert not (REPO / "adapters" / "AGENTS.md").exists()
    assert not (REPO / "policy" / "compiled").exists()


def test_every_agents_md_entry_resolves_to_the_compiled_file(tmp_env: Path) -> None:
    paths = resolve_paths()
    targets = _load_adapter_targets(tmp_env, paths=paths)
    agents = [t for t in targets if t.name in ("AGENTS.md", "antigravity-AGENTS.md")]
    assert {t.name for t in agents} == {"AGENTS.md", "antigravity-AGENTS.md"}
    assert all(t.source == paths.agents_md_out() for t in agents)
    others = [t for t in targets if t not in agents]
    assert others and all(t.source.parent == paths.adapter_dirs()[0] or
                          paths.adapter_dirs()[0] in t.source.parents for t in others)


def test_doctor_compares_deployed_agents_md_with_the_compiled_one(tmp_env: Path, tmp_path: Path) -> None:
    from harness.observability.doctor import _check_deployed_adapters_hash

    compiled = tmp_path / "compiled" / "AGENTS.md"
    compiled.parent.mkdir()
    compiled.write_text("compilado\n", encoding="utf-8")
    for t in load_deploy_targets(REPO / "adapters", tmp_env, agents_md=compiled):
        t.destination.parent.mkdir(parents=True, exist_ok=True)
        t.destination.write_bytes(t.source.read_bytes())
    assert _check_deployed_adapters_hash(REPO / "adapters", tmp_env, agents_md=compiled).ok
    compiled.write_text("recompilado\n", encoding="utf-8")
    res = _check_deployed_adapters_hash(REPO / "adapters", tmp_env, agents_md=compiled)
    assert not res.ok and "AGENTS.md: drifted" in res.detail


def test_deploy_to_tmp_home_writes_the_compiled_agents_md(tmp_env: Path, capsys) -> None:
    assert cli_main(["policy", "compile"]) == 0
    compiled = resolve_paths().agents_md_out()
    assert compiled.is_file()
    (tmp_env / ".gemini" / "antigravity").mkdir(parents=True)  # Antigravity instalado: su copia también se despliega
    assert cli_main(["deploy", "--home", str(tmp_env)]) == 0
    out = capsys.readouterr().out
    assert "missing_source" not in out
    want = compiled.read_bytes()
    assert (tmp_env / "AGENTS.md").read_bytes() == want
    # sin capa: namespace `harness`
    assert (tmp_env / ".gemini" / "config" / "plugins" / "harness" / "rules" / "AGENTS.md").read_bytes() == want
    assert cli_main(["deploy", "--dry-run", "--home", str(tmp_env)]) == 0
    dry = capsys.readouterr().out
    assert "[DRY-RUN] AGENTS.md: in_sync" in dry
