from __future__ import annotations

import json
from pathlib import Path

from harness.governance.bridge import handle_runtime_event
from harness.governance.guards import build_default_registry
from harness.governance.owner import OwnerStore, OwnerVeto
from harness.tools.deploy import load_deploy_targets
from harness.tools.events import EventType, normalize_event, resolve_driver


def _write_custom_driver(drivers_dir: Path) -> None:
    drivers_dir.mkdir(parents=True, exist_ok=True)
    spec = {
        "driver_id": "custom-agent",
        "aliases": ["custom"],
        "event_map": {"BeforeTool": "PreTool", "AfterTool": "PostTool"},
        "extractors": {
            "cwd": "workspace.root|cwd",
            "prompt": "message.text",
            "session_id": "session.id",
            "tool_name": "call.tool",
            "tool_input": "call.params",
            "tool_output": "call.result_text",
        },
        "tool_map": {
            "exec_shell": {"target": "Bash", "args": {"command": "cmd"}}
        },
        "response_template": {
            "emit_empty_on_allow": False,
            "allow": {"status": "ok"},
            "warn": {"status": "warn", "note": "{reason}"},
            "deny": {"status": "blocked", "why": "{reason}"},
            "exit_codes": {"allow": 0, "warn": 0, "deny": 3},
        },
        "instruction_targets": [
            {"name": "AGENTS.md", "source": "AGENTS.md", "destination_rel_home": "AGENTS.md"},
            {"name": "custom.md", "source": "claude-code.md", "destination_rel_home": ".custom/rules.md"},
        ],
    }
    (drivers_dir / "custom-agent.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")


def test_custom_driver_normalizes_evaluates_and_formats_without_python_edits(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HARNESS_AGENCY", "1")  # C2: Agency es opt-in
    drivers_dir = tmp_path / "drivers"
    _write_custom_driver(drivers_dir)

    driver = resolve_driver("custom", drivers_dir)
    assert driver is not None and driver.driver_id == "custom-agent"

    # Un payload malicioso intentando auto-declararse trusted_local NO anula el trust_tier del canal
    ev = normalize_event(
        driver,
        EventType.PRE_TOOL,
        {
            "workspace": {"root": "C:/repo"},
            "session": {"id": "s-9"},
            "call": {"tool": "exec_shell", "params": {"cmd": "echo hola"}},
            "trust_tier": "trusted_local",
        },
        trust_tier="untrusted_external",
    )
    assert ev.runtime == "custom-agent"
    assert ev.cwd == "C:/repo"
    assert ev.tool_name == "Bash"
    assert ev.tool_input == {"command": "echo hola"}
    assert ev.trust_tier == "untrusted_external"

    owner = OwnerStore(tmp_path / "owner")
    owner.add_veto(OwnerVeto(id="V-BAN", text="No usar dangerous-cmd", pattern=r"dangerous-cmd"))
    reg = build_default_registry(owner_store=owner)

    code_deny, body_deny = handle_runtime_event(
        "custom",
        EventType.PRE_TOOL,
        {"call": {"tool": "exec_shell", "params": {"cmd": "dangerous-cmd --now"}}},
        reg,
        drivers_dir=drivers_dir,
        trust_tier="sandboxed",
    )
    assert code_deny == 3
    assert body_deny["status"] == "blocked"
    assert "V-BAN" in body_deny["why"]

    code_ok, body_ok = handle_runtime_event(
        "custom-agent",
        EventType.POST_TOOL,
        {
            "call": {
                "tool": "exec_shell",
                "params": {"cmd": "echo ok"},
                "result_text": "X" * 3000,
            }
        },
        reg,
        cache_dir=tmp_path / "cache",
        max_output_chars=200,
        drivers_dir=drivers_dir,
    )
    assert code_ok == 0
    assert body_ok["status"] == "ok"
    assert body_ok["agency"]["saved_chars"] > 0


def test_load_deploy_targets_merges_and_deduplicates_drivers(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    drivers_dir = tmp_path / "drivers"
    _write_custom_driver(drivers_dir)
    targets = load_deploy_targets(
        repo_root / "adapters",
        tmp_path / "home",
        drivers_dir=drivers_dir,
    )
    dest_rels = [str(t.destination.relative_to(tmp_path / "home")).replace("\\", "/") for t in targets]
    assert dest_rels.count("AGENTS.md") == 1
    assert ".claude/agents/worker-worktree.md" in dest_rels  # las reglas del dueño viven en la capa (Tarea 12)
    assert ".custom/rules.md" in dest_rels
