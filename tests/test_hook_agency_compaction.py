from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def test_cli_hook_post_tool_agency_compaction_subprocess(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["HARNESS_STATE_ROOT"] = str(tmp_path / "state")
    env["HARNESS_AGENCY"] = "1"  # C2: Agency es opt-in
    env["HARNESS_MEMORY_ROOT"] = str(tmp_path / "memory")
    env["HARNESS_DATA_ROOT"] = str(tmp_path / "data")
    long_out = "\n".join(f"row-{i:03d}: salida larga" for i in range(250))
    payload = {
        "toolCall": {"name": "run_command", "args": {"CommandLine": "py -X utf8 -m pytest"}},
        "tool_output": long_out,
    }
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "harness", "hook", "antigravity", "PostTool"],
        cwd=str(repo_root),
        env=env,
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0
    resp = json.loads(proc.stdout)
    assert resp["agency"]["saved_chars"] > 0
    assert Path(resp["agency"]["artifact_path"]).is_file()
