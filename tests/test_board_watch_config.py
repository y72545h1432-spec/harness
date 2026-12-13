"""`[board]` y `[watch]` de `overlay.toml`: que la tabla exista enciende la pieza; sin ella el gancho ni la importa."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from harness.execution.config import BoardConfig, ConfigError, WatchConfig, load_overlay

REPO = Path(__file__).resolve().parents[1]


def _overlay(tmp_path: Path, body: str) -> Path:
    d = tmp_path / "ov"
    d.mkdir(exist_ok=True)
    (d / "overlay.toml").write_text(body, encoding="utf-8")
    return d


def test_without_the_tables_both_are_off(tmp_path):
    cfg = load_overlay(_overlay(tmp_path, ""))
    assert cfg.board is None and cfg.watch is None


def test_an_empty_table_turns_the_piece_on_with_its_defaults(tmp_path):
    cfg = load_overlay(_overlay(tmp_path, "[board]\n[watch]\n"))
    assert cfg.board == BoardConfig()
    assert cfg.board.refresh == () and cfg.board.view_command is None and cfg.board.waiting_pattern is None
    assert cfg.watch == WatchConfig() and cfg.watch.repos == ()
    assert "AGENTS.md" in cfg.watch.rule_files


def test_values_are_read(tmp_path):
    cfg = load_overlay(_overlay(tmp_path, """
[board]
refresh = ["{python}", "-m", "boardgen", "run"]
refresh_cwd = "~"
view_command = "boardgen show"
waiting_pattern = 'T\\d+'
[watch]
repos = ["~/one", "~/two"]
rule_files = ["AGENTS.md", "RULES.md"]
"""))
    assert cfg.board.refresh == ("{python}", "-m", "boardgen", "run") and cfg.board.refresh_cwd == Path.home()
    assert cfg.board.view_command == "boardgen show" and cfg.board.waiting_pattern == r"T\d+"
    assert cfg.watch.repos == (Path.home() / "one", Path.home() / "two")
    assert cfg.watch.rule_files == ("AGENTS.md", "RULES.md")


@pytest.mark.parametrize("body,key", [
    ("board = 3\n", "board"), ("watch = []\n", "watch"), ('[board]\nrefresh = "cmd"\n', "board.refresh"),
    ("[board]\nwaiting_pattern = '('\n", "board.waiting_pattern"), ("[watch]\nrepos = [1]\n", "watch.repos"),
    ('[watch]\nrepos = ["one"]\n', "watch.repos"),
])
def test_a_wrong_value_is_a_config_error(tmp_path, body, key):
    with pytest.raises(ConfigError) as ei:
        load_overlay(_overlay(tmp_path, body))
    assert ei.value.key == key


def test_config_show_names_both(tmp_path, monkeypatch, capsys):
    from harness.__main__ import main

    monkeypatch.setenv("HARNESS_OVERLAY", str(_overlay(tmp_path, '[board]\n[watch]\nrepos = ["~/one"]\n')))
    assert main(["config", "show"]) == 0
    out = capsys.readouterr().out
    assert "board: on" in out and "watch: on" in out and "one" in out
    monkeypatch.setenv("HARNESS_OVERLAY", str(_overlay(tmp_path, "")))
    assert main(["config", "show"]) == 0
    out = capsys.readouterr().out
    assert "board: off" in out and "watch: off" in out


_PROBE = r"""
import io, json, sys
sys.path.insert(0, sys.argv[1])
from harness import _hook_entry
for ev, extra in (("SessionStart", {}), ("UserPromptSubmit", {"prompt": "hi"}),
                  ("PostToolUse", {"tool_name": "Bash", "tool_input": {"command": "ls"}, "tool_response": {}}), ("Stop", {})):
    sys.stdin = io.StringIO(json.dumps({"cwd": sys.argv[2], "session_id": "s", **extra}))
    assert _hook_entry._run(["hook", "claude-code", ev]) == 0
mods = ("harness.context.cierres", "harness.context.tablero_brief", "harness.context.master_watch")
sys.stderr.write("PROBE " + json.dumps([m for m in mods if m in sys.modules]))
"""


def _loaded_by_the_hook(tmp_path: Path, overlay: str) -> list[str]:
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    env = dict(os.environ, HARNESS_STATE_ROOT=str(tmp_path / "st"), HARNESS_OVERLAY=overlay, HARNESS_MASTER_WATCH="0",
               HARNESS_MEMORY_ROOT=str(tmp_path / "mem"))
    env.pop("PYTHONPATH", None)
    proc = subprocess.run([sys.executable, "-X", "utf8", "-c", _PROBE, str(REPO), str(work)], capture_output=True,
                          text=True, encoding="utf-8", env=env, timeout=120, check=False)
    assert "PROBE " in proc.stderr, proc.stderr
    return json.loads(proc.stderr.rsplit("PROBE ", 1)[1])


def test_the_hook_does_not_even_import_them_when_they_are_off(tmp_path):
    assert _loaded_by_the_hook(tmp_path, "none") == []
    assert _loaded_by_the_hook(tmp_path, str(_overlay(tmp_path, ""))) == []
    # Control: encendidas sí se cargan; si la sonda no viera nada nunca, la prueba de arriba no diría nada.
    assert len(_loaded_by_the_hook(tmp_path, str(_overlay(tmp_path, "[board]\n[watch]\n")))) == 3
