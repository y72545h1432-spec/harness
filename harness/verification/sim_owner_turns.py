"""SIM `owner_turn_interactive`: reproduce transcripts reales de Claude Code (solo lectura, sin modelo) y mide el
clasificador de turnos del dueño de G11 (`harness.governance.owner_turns`).

Para cada mensaje de usuario de texto sintetiza la entrada que recibiría `UserPromptSubmit` y la pasa por el
clasificador con el transcript cortado justo después de ese mensaje. Mide: % de turnos `human` interactivos que
salen `owner` (objetivo 100 %), cuántos que no son del dueño salen `owner` (objetivo 0) y la latencia
(objetivo p90 < 50 ms). Aparte, repite con el transcript cortado justo antes del mensaje (el hook corre antes de que
se escriba) para ver qué hace la vía `pending`. La salida solo lleva cuentas, hashes cortos y rutas: nunca texto."""
from __future__ import annotations

import json
import time
from collections import Counter
from pathlib import Path
from typing import Any

from harness.context.sim import SimEntry
from harness.governance.owner_turns import (
    INTERACTIVE_ENTRYPOINTS, TAIL_BYTES, _message_text, classify, text_hash,
)

SIM_ID = "owner_turn_interactive"
TARGET_P90_MS = 50.0

OWNER_TURN_SIM_ENTRIES: tuple[SimEntry, ...] = (
    SimEntry(
        id=SIM_ID,
        layer="governance",
        component="owner_turns",
        problem=(
            "no hook kept the turns of the owner: the text of any caller was taken as theirs, and a `claude -p` also "
            "fires UserPromptSubmit. Without a reliable record of interactive human turns, no sentence of theirs can "
            "authorize anything"
        ),
        change_summary=(
            "owner_turns.jsonl in shadow mode: the hook sorts each UserPromptSubmit of Claude Code by its twin message in "
            "the transcript (turnOrigin == human, interactive entrypoint, no compaction or sidechain); without a twin it "
            "stays pending and is settled later. It authorizes nothing yet"
        ),
        prediction=(
            "100% of the interactive human turns as owner, 0 others as owner, p90 < 50 ms with a 50 MB transcript, "
            "replaying real transcripts"
        ),
        observed_outcome="pending: not run yet (py -X utf8 -m harness sim owner-turns --limit 400 --record)",
        model_version="claude-sonnet-5-5",
        retire_when="the UserPromptSubmit hook of Claude Code carries a signed mark of human origin",
        status="pending",
    ),
)


def _pct(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, int(round(pct / 100.0 * len(ordered))) - 1))]


def _window(buf: bytes, end: int) -> bytes:
    """La ventana de `TAIL_BYTES` que vería `read_tail` si el fichero acabara en `end`."""
    start = max(0, end - TAIL_BYTES)
    data = buf[start:end]
    if start > 0:
        nl = data.find(b"\n")
        data = data[nl + 1:] if nl >= 0 else b""
    return data


def _user_text_messages(buf: bytes):
    """`(inicio, fin, evento, texto)` de cada mensaje de usuario de texto del transcript, en orden."""
    pos = 0
    n = len(buf)
    while pos < n:
        nl = buf.find(b"\n", pos)
        end = n if nl < 0 else nl + 1
        raw = buf[pos:end]
        if (b'"type":"user"' in raw or b'"type": "user"' in raw) and b'"tool_result"' not in raw:
            try:
                ev = json.loads(raw)
            except ValueError:
                ev = None
            if isinstance(ev, dict) and ev.get("type") == "user":
                text = _message_text(ev)
                if text is not None and text.strip():
                    yield pos, end, ev, text
        pos = end


def _label(ev: dict[str, Any]) -> str:
    """Etiqueta verdadera por los campos del transcript, independiente del clasificador."""
    if ev.get("isCompactSummary"):
        return "compaction"
    if ev.get("isSidechain"):
        return "sidechain"
    if str(ev.get("entrypoint") or "") not in INTERACTIVE_ENTRYPOINTS:
        return f"entrypoint:{ev.get('entrypoint') or 'none'}"
    origin = ev.get("turnOrigin")
    return "human" if origin == "human" else f"origin:{origin or 'none'}"


def replay(files: list[Path]) -> dict[str, Any]:
    lat: list[float] = []
    labels: Counter[str] = Counter()
    owner_by_label: Counter[str] = Counter()
    not_owner_hashes: list[str] = []
    before: Counter[str] = Counter()
    before_stale_owner: list[str] = []
    skipped = 0
    for f in files:
        try:
            buf = f.read_bytes()
        except OSError:
            skipped += 1
            continue
        for start, end, ev, text in _user_text_messages(buf):
            label = _label(ev)
            labels[label] += 1
            data = _window(buf, end)
            t0 = time.perf_counter()
            verdict = classify(text, None, "", data=data)
            lat.append((time.perf_counter() - t0) * 1000.0)
            if verdict["status"] == "owner":
                owner_by_label[label] += 1
                if label != "human" and len(not_owner_hashes) < 5:
                    not_owner_hashes.append(f"{text_hash(text)[:12]}@{f.name[:12]}")
            # El hook corre antes de que el mensaje esté escrito: transcript cortado justo antes.
            env = str(ev.get("entrypoint") or "")
            pre = classify(text, None, env, data=_window(buf, start))
            before[f"{label}->{pre['status']}"] += 1
            if pre["status"] == "owner" and label != "human" and len(before_stale_owner) < 5:
                before_stale_owner.append(f"{text_hash(text)[:12]}@{f.name[:12]}")
    human = labels["human"]
    human_owner = owner_by_label["human"]
    non_owner_total = sum(c for k, c in labels.items() if k != "human")
    non_owner_as_owner = sum(c for k, c in owner_by_label.items() if k != "human")
    before_h = {k: v for k, v in before.items() if k.startswith("human->")}
    before_n = {k: v for k, v in before.items() if not k.startswith("human->")}
    p90 = _pct(lat, 90)
    return {
        "sim_id": SIM_ID,
        "files": len(files) - skipped,
        "files_skipped": skipped,
        "messages": sum(labels.values()),
        "human_interactive": human,
        "human_as_owner": human_owner,
        "human_as_owner_pct": round(100.0 * human_owner / human, 2) if human else None,
        "non_owner_total": non_owner_total,
        "non_owner_as_owner": non_owner_as_owner,
        "non_owner_as_owner_samples": not_owner_hashes,
        "labels": dict(labels.most_common()),
        "latency_ms": {"p50": round(_pct(lat, 50), 3), "p90": round(p90, 3), "max": round(max(lat), 3) if lat else 0.0},
        "before_cut": {
            "human": dict(before_h),
            "non_owner_by_result": dict(Counter(k.split("->")[1] for k in before_n for _ in range(before_n[k]))),
            "non_owner_stale_owner": sum(v for k, v in before_n.items() if k.endswith("->owner")),
            "non_owner_stale_owner_samples": before_stale_owner,
        },
        "targets": {
            "human_as_owner_100pct": bool(human) and human_owner == human,
            "non_owner_as_owner_zero": non_owner_as_owner == 0,
            "p90_under_50ms": p90 < TARGET_P90_MS,
        },
    }


def recent_transcripts(limit: int, projects_dir: Path | None = None) -> list[Path]:
    root = projects_dir or (Path.home() / ".claude" / "projects")
    if not root.is_dir():
        return []
    files = [p for p in root.rglob("*.jsonl") if p.is_file()]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files[:limit]


def outcome_text(res: dict[str, Any]) -> str:
    return (
        f"{res['files']} transcripts, {res['messages']} text messages: interactive human as owner "
        f"{res['human_as_owner']}/{res['human_interactive']} ({res['human_as_owner_pct']} %); others as owner "
        f"{res['non_owner_as_owner']}/{res['non_owner_total']}; latency p50={res['latency_ms']['p50']} ms "
        f"p90={res['latency_ms']['p90']} ms; cut before the message, others taken as owner because of the previous twin: "
        f"{res['before_cut']['non_owner_stale_owner']}"
    )


def sim_entry_with_outcome(res: dict[str, Any]) -> SimEntry:
    from dataclasses import replace
    ok = all(res["targets"].values())
    return replace(OWNER_TURN_SIM_ENTRIES[0], observed_outcome=outcome_text(res),
                   status="active" if ok else "pending")
