"""Vistas modulares del centro de mando (/mando)."""

from __future__ import annotations

import html
from dataclasses import asdict
from typing import Any

from harness.context.sim import SimStore
from harness.execution.config import load_overlay
from harness.execution.paths import HarnessPaths
from harness.governance.owner import OwnerStore
from harness.governance.policy import LayeredDecisionStore, verify_policy
from harness.observability.doctor import run_doctor
from harness.observability.telemetry import TelemetryStore


def build_permissions_view(paths: HarnessPaths) -> dict[str, Any]:
    """Permisos vigentes (la base y la capa, ya fundidas) con su alcance y el comando que quita cada uno.

    Un tema que empieza por el nombre de un plugin de la capa vale solo en el proyecto de ese plugin; el resto, en todo.
    """
    projects = {p.name for p in load_overlay(paths.overlay_root).plugins} if paths.overlay_root is not None else set()
    active = LayeredDecisionStore(paths.decision_layers()).active().values()
    items: list[dict[str, str]] = []
    for d in sorted((d for d in active if d.domain == "permission"), key=lambda d: d.topic_key):
        prefix = d.topic_key.split(".", 1)[0]
        items.append({
            "id": d.id,
            "topic_key": d.topic_key,
            "title": d.title,
            "scope": prefix if prefix in projects else "global",
            "decided_at": d.decided_at[:10],
            "revoke": f'py -X utf8 -m harness decide retire {d.topic_key} --domain permission --reason "<why>"',
        })
    project = sum(1 for i in items if i["scope"] != "global")
    return {"count": len(items), "global": len(items) - project, "project": project, "items": items}


def sim_reference_model(paths: HarnessPaths, sim: SimStore) -> str | None:
    """`[sim] current_model` de la capa o, sin él, el modelo de la ficha más nueva."""
    return sim.reference_model(load_overlay(paths.overlay_root).sim.current_model if paths.overlay_root else None)


def build_mando_snapshot(
    paths: HarnessPaths,
    *,
    owner_store: OwnerStore | None = None,
    telemetry_store: TelemetryStore | None = None,
    sim_store: SimStore | None = None,
    current_model: str | None = None,
    day: str | None = None,
) -> dict[str, Any]:
    """Construye los bloques del panel /mando sin efectos secundarios."""
    doc = run_doctor(paths)
    owner = owner_store or OwnerStore(paths.state_root / "owner")
    telemetry = telemetry_store or TelemetryStore(paths.logs_dir())
    sim = sim_store or SimStore(paths.sim_file())

    summaries = telemetry.summarize_day(day)
    breaches = telemetry.detect_budget_breaches(summaries)
    current_model = current_model or sim_reference_model(paths, sim)
    retire = sim.retirement_candidates(current_model)
    pol_present = any(ledger.is_file() for _, ledger in paths.decision_layers())
    pol = verify_policy(paths) if pol_present else None
    perms = build_permissions_view(paths) if pol_present else {"count": 0, "global": 0, "project": 0, "items": []}

    return {
        "doctor": {
            "ok": doc.ok,
            "passed": sum(1 for c in doc.checks if c.ok),
            "total": len(doc.checks),
            "checks": [asdict(c) for c in doc.checks],
        },
        "owner": {
            "active_vetos": [asdict(v) for v in owner.active_vetos()],
            "open_requests": [asdict(r) for r in owner.open_requests()],
        },
        "policy": {
            "present": pol_present,
            "ok": pol.ok if pol is not None else True,
            "active": pol.active_count if pol is not None else 0,
            "superseded": pol.superseded_count if pol is not None else 0,
            "retired": pol.retired_count if pol is not None else 0,
        },
        "permissions": perms,
        "guards_health": {
            "summaries": {k: asdict(v) for k, v in summaries.items()},
            "breaches": breaches,
        },
        "sim_retirement": {
            "current_model": current_model,
            "candidates": [asdict(e) for e in retire],
        },
        "boundaries": {
            "code_root": str(paths.code_root),
            "state_root": str(paths.state_root),
            "memory_root": str(paths.memory_root),
            "data_root": str(paths.data_root),
        },
    }


def render_mando_text(snapshot: dict[str, Any]) -> str:
    """Renderiza el estado de /mando en texto plano compacto."""
    doc = snapshot["doctor"]
    owner = snapshot["owner"]
    gh = snapshot["guards_health"]
    sim = snapshot["sim_retirement"]
    lines = [
        f"HARNESS SUMMARY | doctor={doc['passed']}/{doc['total']} ({'PASS' if doc['ok'] else 'FAIL'})",
        f"Owner: {len(owner['active_vetos'])} active vetoes | {len(owner['open_requests'])} open requests",
        f"Guards: {len(gh['summaries'])} with metrics | {len(gh['breaches'])} over their limits",
        f"SIM cards to review ({sim['current_model'] or 'no reference model'}): {len(sim['candidates'])}",
    ]
    pol = snapshot.get("policy") or {}
    if pol.get("present"):
        lines.append(
            f"Policy: {'PASS' if pol['ok'] else 'FAIL'} ({pol['active']} active / {pol['superseded']} superseded / "
            f"{pol['retired']} retired)"
        )
    perms = snapshot.get("permissions") or {}
    if perms.get("count"):
        lines.append(
            f"Active permissions: {perms['count']} ({perms['global']} global, {perms['project']} in one project); "
            "remove one with `harness decide retire <topic>`"
        )
    for b in gh["breaches"]:
        lines.append(f"  OVER ITS LIMIT: {b}")
    return "\n".join(lines)


def render_mando_html(snapshot: dict[str, Any]) -> str:
    """Renderiza una vista HTML segura (escapada contra XSS) de /mando."""
    doc = snapshot["doctor"]
    owner = snapshot["owner"]
    gh = snapshot["guards_health"]
    sim = snapshot["sim_retirement"]
    status_label = html.escape("PASS" if doc["ok"] else "FAIL")

    veto_items = "".join(
        f"<li><strong>{html.escape(str(v['id']))}</strong>: {html.escape(str(v['text']))}</li>"
        for v in owner["active_vetos"]
    )
    req_items = "".join(
        f"<li><strong>{html.escape(str(r['id']))}</strong>: {html.escape(str(r['title']))}</li>"
        for r in owner["open_requests"]
    )
    breach_items = "".join(
        f"<li>{html.escape(str(b))}</li>" for b in gh["breaches"]
    )
    perms = snapshot.get("permissions") or {"items": []}
    perm_items = "".join(
        f"<li><strong>{html.escape(str(p['topic_key']))}</strong> ({html.escape(str(p['scope']))}, "
        f"{html.escape(str(p['decided_at']))}): {html.escape(str(p['title']))}<br>"
        f"<code>{html.escape(str(p['revoke']))}</code></li>"
        for p in perms["items"]
    )
    sim_items = "".join(
        f"<li><strong>{html.escape(str(c['id']))}</strong> ({html.escape(str(c['component']))}): "
        f"{html.escape(str(c['retire_when']))}</li>"
        for c in sim["candidates"]
    )

    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<title>Harness summary</title></head><body>"
        f"<h1>Harness summary: {status_label} ({doc['passed']}/{doc['total']})</h1>"
        f"<section><h2>Active vetoes ({len(owner['active_vetos'])})</h2><ul>{veto_items}</ul></section>"
        f"<section><h2>Open requests ({len(owner['open_requests'])})</h2><ul>{req_items}</ul></section>"
        f"<section><h2>Active permissions ({len(perms['items'])})</h2><ul>{perm_items}</ul></section>"
        f"<section><h2>Guards over their limits ({len(gh['breaches'])})</h2><ul>{breach_items}</ul></section>"
        f"<section><h2>SIM cards to review ({len(sim['candidates'])})</h2><ul>{sim_items}</ul></section>"
        "</body></html>"
    )
