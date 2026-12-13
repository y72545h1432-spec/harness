"""Medición reproducible SIM sobre comandos y llamadas reales (sin filtrar texto crudo)."""
from __future__ import annotations

import argparse
import json
import math
import statistics
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from harness.execution.paths import code_root_of_package, core_drivers_dir
from harness.governance.guards import credentials_guard, make_confirm_guard, tool_boundary_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent, normalize_event, resolve_driver


def extract_recent_shell_commands(
    *,
    projects_dir: Path | None = None,
    limit: int = 1500,
    max_files: int = 80,
) -> list[str]:
    """Extrae comandos reales `Bash`/`PowerShell` de transcripts JSONL recientes (más nuevos primero)."""
    root = projects_dir or (Path.home() / ".claude" / "projects")
    if not root.is_dir():
        return []
    files = sorted(root.rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:max_files]
    commands: list[str] = []
    for jf in files:
        try:
            text = jf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            if not line.strip() or '"tool_use"' not in line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            msg = ev.get("message")
            content = msg.get("content") if isinstance(msg, dict) else ev.get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                if block.get("name") not in ("Bash", "PowerShell"):
                    continue
                inp = block.get("input") or {}
                cmd = str(inp.get("command") or inp.get("CommandLine") or "").strip()
                if cmd:
                    commands.append(cmd)
                    if len(commands) >= limit:
                        return commands
    return commands


def _decode_agy_args(raw_args: Any) -> dict[str, Any]:
    if not isinstance(raw_args, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in raw_args.items():
        if isinstance(v, str) and len(v) >= 2 and v[0] in ('"', "{", "["):
            try:
                out[k] = json.loads(v)
                continue
            except ValueError:
                pass
        out[k] = v
    return out


def extract_recent_antigravity_tool_calls(
    *,
    brain_dir: Path | None = None,
    limit: int = 1000,
    max_files: int = 25,
) -> list[dict[str, Any]]:
    """Extrae `tool_calls` reales de transcripts JSONL recientes de Antigravity."""
    root = brain_dir or (Path.home() / ".gemini" / "antigravity" / "brain")
    if not root.is_dir():
        return []
    dirs = sorted(root.glob("*/.system_generated/logs"), key=lambda p: p.stat().st_mtime, reverse=True)[:max_files]
    calls: list[dict[str, Any]] = []
    for log_dir in dirs:
        full_tf = log_dir / "transcript_full.jsonl"
        tf = full_tf if full_tf.is_file() and full_tf.stat().st_size > 0 else (log_dir / "transcript.jsonl")
        if not tf.is_file():
            continue
        try:
            text = tf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            if not line.strip() or '"tool_calls"' not in line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict) or ev.get("type") != "PLANNER_RESPONSE":
                continue
            tcs = ev.get("tool_calls")
            if not isinstance(tcs, list):
                continue
            for tc in tcs:
                if not isinstance(tc, dict) or not tc.get("name"):
                    continue
                calls.append({"name": str(tc["name"]), "args": _decode_agy_args(tc.get("args"))})
                if len(calls) >= limit:
                    return calls
    return calls


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 4)


def measure_antigravity_tool_calls(
    tool_calls: Iterable[dict[str, Any]],
    *,
    drivers_dir: Path | None = None,
) -> dict[str, Any]:
    """Evalúa `tool_boundary_guard` sobre llamadas reales normalizadas con el driver de Antigravity."""
    d_dir = drivers_dir or core_drivers_dir(code_root_of_package())
    driver = resolve_driver("antigravity", d_dir)
    if driver is None:
        raise FileNotFoundError(f"the Antigravity driver is not in {d_dir}")

    latencies: list[float] = []
    denies = 0
    asks = 0
    warns = 0
    reasons: Counter[str] = Counter()
    unmapped_seen: Counter[str] = Counter()
    n = 0
    for tc in tool_calls:
        if not isinstance(tc, dict) or not tc.get("name"):
            continue
        n += 1
        ev = normalize_event(
            driver,
            EventType.PRE_TOOL,
            {"cwd": str(d_dir.parents[1]), "toolCall": tc},
            trust_tier="trusted_local",
        )
        if not ev.tool_mapped and not ev.tool_in_ui_allowlist and ev.raw_tool_name:
            unmapped_seen[ev.raw_tool_name] += 1
        t0 = time.perf_counter()
        dec = tool_boundary_guard(ev)
        latencies.append((time.perf_counter() - t0) * 1000.0)
        if dec.decision is DecisionKind.DENY:
            denies += 1
            reasons[dec.reason.split("(", 1)[0].strip()[:60] or "deny"] += 1
        elif dec.decision is DecisionKind.ASK:
            asks += 1
            reasons[dec.reason.split("(", 1)[0].strip()[:60] or "ask"] += 1
        elif dec.decision is DecisionKind.WARN:
            warns += 1
            reasons[dec.reason.split("(", 1)[0].strip()[:60] or "warn"] += 1

    match_count = denies + asks + warns
    rate = round((match_count / n) * 100.0, 3) if n else 0.0
    return {
        "n_events": n,
        "p50_ms": round(statistics.median(latencies), 4) if latencies else 0.0,
        "p90_ms": _percentile(latencies, 90.0),
        "p99_ms": _percentile(latencies, 99.0),
        "deny_count": denies,
        "ask_count": asks,
        "warn_count": warns,
        "match_count": match_count,
        "match_rate_pct": rate,
        "note": "match_rate_pct is an upper bound of the false positives (it includes real hits)",
        "by_reason_prefix": dict(reasons),
        "unmapped_tools_seen": dict(unmapped_seen),
    }


def measure_real_commands(
    commands: Iterable[str],
    *,
    state_root: Path | None = None,
    antigravity_calls: Iterable[dict[str, Any]] | None = None,
) -> dict:
    """Evalúa `credentials_guard`, `confirm_guard` y opcionalmente `tool_boundary_guard`."""
    cmds = [str(c) for c in commands if str(c).strip()]
    n = len(cmds)
    tmp_ctx = tempfile.TemporaryDirectory(prefix="harness-sim-measure-") if state_root is None else None
    effective_state = Path(state_root) if state_root is not None else Path(tmp_ctx.name)  # type: ignore[union-attr]
    try:
        confirm_fn = make_confirm_guard(state_root=effective_state)
        guards = {
            "credentials_guard": credentials_guard,
            "confirm_guard": confirm_fn,
        }
        report_guards: dict[str, dict] = {}
        for gid, fn in guards.items():
            latencies: list[float] = []
            denies = 0
            asks = 0
            warns = 0
            reasons: Counter[str] = Counter()
            for cmd in cmds:
                ev = HarnessEvent(
                    event_type=EventType.PRE_TOOL,
                    runtime="claude-code",
                    cwd=str(effective_state),
                    tool_name="Bash",
                    tool_input={"command": cmd},
                )
                t0 = time.perf_counter()
                dec = fn(ev)
                dt_ms = (time.perf_counter() - t0) * 1000.0
                latencies.append(dt_ms)
                if dec.decision is DecisionKind.DENY:
                    denies += 1
                    tag = dec.reason.split("(", 1)[0].strip()[:60] or "deny"
                    reasons[tag] += 1
                elif dec.decision is DecisionKind.ASK:
                    asks += 1
                    tag = dec.reason.split("(", 1)[0].strip()[:60] or "ask"
                    reasons[tag] += 1
                elif dec.decision is DecisionKind.WARN:
                    warns += 1
            match_count = denies + asks + warns
            rate = round((match_count / n) * 100.0, 3) if n else 0.0
            report_guards[gid] = {
                "p50_ms": round(statistics.median(latencies), 4) if latencies else 0.0,
                "p90_ms": _percentile(latencies, 90.0),
                "p99_ms": _percentile(latencies, 99.0),
                "deny_count": denies,
                "ask_count": asks,
                "warn_count": warns,
                "match_count": match_count,
                "match_rate_pct": rate,
                "note": "match_rate_pct is an upper bound of the false positives (it includes real hits)",
                "by_reason_prefix": dict(reasons),
            }
        if antigravity_calls is not None:
            report_guards["tool_boundary_guard"] = measure_antigravity_tool_calls(antigravity_calls)
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": "claude_projects_jsonl_and_antigravity_transcripts",
            "n_commands": n,
            "guards": report_guards,
        }
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="harness.verification.sim_measure")
    parser.add_argument("--out", required=True, help="JSON file where the SIM measurement is saved")
    parser.add_argument("--limit", type=int, default=1500, help="How many real commands to sample at most")
    parser.add_argument("--agy-limit", type=int, default=1000, help="How many Antigravity calls to sample at most")
    args = parser.parse_args(argv)

    cmds = extract_recent_shell_commands(limit=args.limit)
    agy_calls = extract_recent_antigravity_tool_calls(limit=args.agy_limit)
    result = measure_real_commands(cmds, antigravity_calls=agy_calls)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"out": str(out_path), "n_commands": result["n_commands"], "guards": result["guards"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
