from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def _run_cli(args: list[str], tmp_path: Path, stdin_payload: dict | None = None) -> subprocess.CompletedProcess[str]:
    repo_root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["HARNESS_STATE_ROOT"] = str(tmp_path / "state")
    env["HARNESS_MEMORY_ROOT"] = str(tmp_path / "memory")
    env["HARNESS_DATA_ROOT"] = str(tmp_path / "data")
    stdin_text = json.dumps(stdin_payload) if stdin_payload is not None else ""
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "harness", *args],
        cwd=str(repo_root),
        env=env,
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_cli_hook_claude_denies_secret_and_logs_telemetry(tmp_path: Path) -> None:
    proc = _run_cli(
        ["hook", "claude", "PreTool"],
        tmp_path,
        {"tool_name": "Bash", "tool_input": {"command": "cat .env"}},
    )
    assert proc.returncode == 2
    out = json.loads(proc.stdout)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"

    events_file = tmp_path / "state" / "logs" / "events.jsonl"
    assert events_file.is_file()
    assert "hook:PreTool" in events_file.read_text(encoding="utf-8")


def test_cli_hook_claude_allows_innocuous_mention(tmp_path: Path) -> None:
    proc = _run_cli(
        ["hook", "claude", "PreTool"],
        tmp_path,
        {"tool_name": "Bash", "tool_input": {"command": 'git commit -m "ajusta regla .env"'}},
    )
    assert proc.returncode == 0
    assert proc.stdout.strip() == ""


def test_cli_hook_antigravity_denies_and_allows(tmp_path: Path) -> None:
    deny_proc = _run_cli(
        ["hook", "antigravity", "PreTool"],
        tmp_path,
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "cat .env"}}},
    )
    assert deny_proc.returncode == 0
    assert json.loads(deny_proc.stdout)["decision"] == "deny"

    allow_proc = _run_cli(
        ["hook", "antigravity", "PreTool"],
        tmp_path,
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "echo hola"}}},
    )
    assert allow_proc.returncode == 0
    assert json.loads(allow_proc.stdout) == {"decision": "allow"}
