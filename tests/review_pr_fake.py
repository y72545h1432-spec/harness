"""`gh` y `claude` de mentira para `test_review_pr.py`: contestan lo que dice `scenario.json`, junto a este fichero, y
apuntan cada llamada en `calls.jsonl`. El escenario viaja por fichero porque el revisor no hereda el entorno."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _changed_lines() -> dict:
    """Las cuentas que GitHub da de ese mismo diff: en 87 PR públicos eran siempre las de sus líneas."""
    hunks = [p.partition(b"\n@@ ")[2] for p in (HERE / "pr.diff").read_bytes().split(b"diff --git ")]
    lines = [ln[:1] for h in hunks for ln in h.split(b"\n")[1:]]
    return {"additions": lines.count(b"+"), "deletions": lines.count(b"-")}


def main(tool: str, args: list[str]) -> int:
    scenario = json.loads((HERE / "scenario.json").read_text(encoding="utf-8"))
    reads_stdin = args[:1] == ["-p"] or "comment" in args
    stdin = sys.stdin.buffer.read().decode("utf-8", "replace") if reads_stdin else ""
    log = HERE / "calls.jsonl"
    previous = [json.loads(ln) for ln in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"tool": tool, "args": args, "stdin": stdin, "env": dict(os.environ),
                             "cwd_entries": os.listdir(".")}) + "\n")
    if args[:2] == ["auth", "status"]:
        print(json.dumps(scenario["account"]))
        return 0 if scenario["account"].get("loggedIn") else 1
    if tool == "claude":
        for line in scenario["stream"]:
            print(line if isinstance(line, str) else json.dumps(line), flush=True)
            time.sleep(scenario.get("claude_pause", 0))
        (HERE / "claude_finished").touch()
        sys.stderr.write(scenario.get("claude_stderr", ""))
        return scenario.get("claude_code", 0)
    if args[:2] == ["pr", "view"]:
        views = scenario["views"]
        seen = sum(c["tool"] == "gh" and c["args"][:2] == ["pr", "view"] for c in previous)
        print(json.dumps({**_changed_lines(), **views[min(seen, len(views) - 1)]}))
    elif args[:2] == ["pr", "comment"]:
        print("https://github.example/comment/1")
    elif args[0] == "api" and "/check-runs" in args[-1]:
        print(json.dumps({"check_runs": scenario["checks"]}))
    elif args[0] == "api" and "/compare/" in args[-1]:
        sys.stdout.buffer.write((HERE / "pr.diff").read_bytes())
        sys.stdout.flush()
        sys.stderr.write(scenario.get("diff_stderr", ""))
        time.sleep(scenario.get("diff_pause", 0))
        return scenario.get("diff_code", 0)
    elif args[0] == "api" and args[-1].count("/") == 2:
        print(json.dumps({"default_branch": scenario["default_branch"]}))
    elif args[0] == "api" and "/contents/" in args[-1] and "Accept: application/vnd.github.raw+json" in args:
        brief = scenario["briefs"].get(args[-1].partition("?ref=")[2] or "default")  # sin `ref`, GitHub da la rama por defecto
        if brief is None:
            sys.stderr.write("gh: Not Found (HTTP 404)\n")
            return 1
        sys.stdout.buffer.write(brief.encode())
    else:
        sys.stderr.write("unexpected call\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))
