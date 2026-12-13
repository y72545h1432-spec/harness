"""Regression tests for critical security bypasses found in the 2026-12-13 harness audit."""

from __future__ import annotations

import json
import os
from pathlib import Path

from harness.governance.guards import make_permissions_guard
from harness.lifecycle import aux_hooks
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind


def _aux_decision(command: str, temp_root: Path, *, tool: str = "Bash", cwd: str | None = None, mode: str = "default"):
    payload = {
        "tool_name": tool,
        "tool_input": {"command": command},
        "cwd": cwd if cwd is not None else str(temp_root),
        "permission_mode": mode,
    }
    root = os.path.normcase(os.path.realpath(str(temp_root)))
    decision, _ = aux_hooks.decide_temp_delete(payload, root=root, rules=[])
    return decision


def test_aux_powershell_comma_array_cannot_escape_temp(tmp_path: Path) -> None:
    temp_root = tmp_path / "temp"
    temp_root.mkdir()
    outside = tmp_path / "important"
    outside.mkdir()
    cmd = f'Remove-Item -Recurse -Force "{temp_root}\\foo,{outside}"'
    assert _aux_decision(cmd, temp_root, tool="PowerShell") is None
    # Unquoted comma-separated array with relative target inside temp_root:
    cmd2 = f"Remove-Item -Recurse -Force foo,{outside}"
    assert _aux_decision(cmd2, temp_root, tool="PowerShell", cwd=str(temp_root)) is None


def test_aux_bare_cd_and_pop_location_invalidate_temp_cwd(tmp_path: Path) -> None:
    temp_root = tmp_path / "temp"
    temp_root.mkdir()
    assert _aux_decision("cd && rm -rf target", temp_root, cwd=str(temp_root)) is None
    assert _aux_decision("cd - && rm -rf target", temp_root, cwd=str(temp_root)) is None
    assert _aux_decision(f'pushd "{temp_root}" && pop-location && rm -rf target', temp_root, tool="PowerShell") is None
    assert _aux_decision(f'pushd "{temp_root}" && popd && rm -rf target', temp_root) is None


def test_aux_harmless_subcommands_reject_substitutions_and_redirections(tmp_path: Path) -> None:
    temp_root = tmp_path / "temp"
    temp_root.mkdir()
    target = temp_root / "scratch"
    target.mkdir()
    outside_file = tmp_path / "outside.txt"
    assert _aux_decision(f'echo $(whoami) && rm -rf "{target}"', temp_root) is None
    assert _aux_decision(f'echo `whoami` && rm -rf "{target}"', temp_root) is None
    assert _aux_decision(f'echo hi > "{outside_file}" && rm -rf "{target}"', temp_root) is None


def test_aux_glob_cannot_delete_temp_claude_dir(tmp_path: Path) -> None:
    temp_root = tmp_path / "temp"
    (temp_root / "claude").mkdir(parents=True)
    assert _aux_decision(f'rm -rf "{temp_root}/claud*"', temp_root) is None
    assert _aux_decision(f'rm -rf "{temp_root}/c*"', temp_root) is None


def test_permissions_guard_rejects_temp_path_traversal(tmp_path: Path) -> None:
    # The repository must live outside every temp folder: under tmp_path, the resolved target would still be in the
    # system temp folder, where writing is allowed on purpose. Nothing is written: the guard only reads the path.
    repo = Path.home() / "harness-test-not-created" / "repo"
    perms = tmp_path / "permissions.json"
    perms.write_text(json.dumps({"perm.write_scope": {"outside_repo": "deny"}}), encoding="utf-8")

    guard = make_permissions_guard(repo_root=repo, compiled_permissions_path=perms)
    # Traversal that contains a "/temp/" marker before resolving outside both temp and the repository.
    traversal = os.path.join(str(repo), "temp", "..", "..", "victim.txt")
    ev = HarnessEvent(
        event_type=EventType.PRE_TOOL,
        runtime=RuntimeKind.CLAUDE_CODE,
        cwd=str(repo),
        tool_name="Write",
        tool_input={"file_path": traversal, "content": "x"},
    )
    dec = guard(ev)
    assert dec.decision is DecisionKind.DENY
