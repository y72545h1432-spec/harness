"""`[[protected_files]]` de `overlay.toml`: los ficheros de credenciales que solo tiene una persona."""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.execution.config import ConfigError, load_overlay
from harness.execution.paths import resolve_paths
from harness.governance.owner import OwnerStore
from harness.hook_cli import _registry_for_payload
from harness.tools.events import DecisionKind, EventType, HarnessEvent

TABLE = "[[protected_files]]\nlabel = \"my vault\"\npattern = '(?i)my-vault[/\\\\]+'\n"


def _layer(root: Path, text: str) -> Path:
    (root / "policy").mkdir(parents=True)
    (root / "policy" / "decisions.json").write_text("[]", encoding="utf-8")
    (root / "overlay.toml").write_text(text, encoding="utf-8")
    return root


def test_se_leen_de_la_capa(tmp_path):
    rules = load_overlay(_layer(tmp_path / "layer", TABLE)).protected_files
    assert [(r.label, r.pattern) for r in rules] == [("my vault", r"(?i)my-vault[/\\]+")]
    assert load_overlay(_layer(tmp_path / "empty", "")).protected_files == ()


@pytest.mark.parametrize("text, key", [
    ("protected_files = 3\n", "protected_files"),
    ("[[protected_files]]\npattern = 'a'\n", "protected_files[0].label"),
    ("[[protected_files]]\nlabel = 'a'\n", "protected_files[0].pattern"),
    ("[[protected_files]]\nlabel = 'a'\npattern = '('\n", "protected_files[0].pattern"),
    ("[[protected_files]]\nlabel = 'a'\npattern = 'x*'\n", "protected_files[0].pattern"),  # casa con todo
])
def test_una_regla_mal_escrita_es_config_rota(tmp_path, text, key):
    with pytest.raises(ConfigError) as err:
        load_overlay(_layer(tmp_path / "layer", text))
    assert err.value.key == key


def _decide(monkeypatch, tmp_path, overlay: str, tool: str, args: dict) -> DecisionKind:
    monkeypatch.setenv("HARNESS_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("HARNESS_OVERLAY", overlay)
    paths = resolve_paths()
    payload = {"cwd": str(tmp_path), "tool_name": tool, "tool_input": args}
    reg = _registry_for_payload(payload, paths, OwnerStore(tmp_path / "owner"))
    event = HarnessEvent(EventType.PRE_TOOL, "claude-code", cwd=str(tmp_path), tool_name=tool, tool_input=args)
    denied = [d.guard_id for d in reg.evaluate(event).decisions if d.decision is DecisionKind.DENY]
    return DecisionKind.DENY if set(denied) & {"credentials_guard", "tool_boundary_guard"} else DecisionKind.ALLOW


@pytest.mark.parametrize("tool, args", [
    ("Read", {"file_path": "C:/x/my-vault/a.txt"}), ("Edit", {"file_path": "C:/x/my-vault/a.txt", "new_string": "x"}),
    ("Bash", {"command": "cat my-vault/a.txt"}), ("Bash", {"command": "sort my-vault/a.txt"}),
    ("mcp__fs__read", {"path": "C:/x/my-vault/a.txt"}),
])
def test_el_hook_los_protege_solo_con_la_capa(monkeypatch, tmp_path, tool, args):
    layer = _layer(tmp_path / "layer", TABLE)
    assert _decide(monkeypatch, tmp_path, str(layer), tool, args) is DecisionKind.DENY
    assert _decide(monkeypatch, tmp_path, "none", tool, args) is DecisionKind.ALLOW
