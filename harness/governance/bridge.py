"""Puente unificado multi-agente dirigido por DriverSpec."""

from __future__ import annotations

import json
import os
import time
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable

from harness.context.agency import compact_tool_output, prune_outputs_cache
from harness.context.continuity import SessionContinuityStore, is_non_interactive_session
from harness.context.memory import MemoryStore, format_recall_snippet
from harness.execution.checkpoint import CheckpointStore, SessionCheckpoint, resolve_project_branch
from harness.execution.paths import code_root_of_package, core_drivers_dir
from harness.governance.registry import GuardRegistry
from harness.governance.resilience_guards import extract_side_constraints
from harness.tools.events import (
    DecisionKind,
    DriverSpec,
    EventType,
    RuntimeKind,
    extract_tool_output,
    from_antigravity_payload,
    from_claude_payload,
    normalize_event,
    resolve_driver,
)


# U11 / §7.9 (i) (SPEC §0.5): el recuerdo automático de `harness-memory` en cada prompt queda APAGADO. Metía hasta 4
# fichas de un agente, sin `origen` ni `autoridad`, por frecuencia de palabras (también con «dame la hora»), y 2 de
# ellas contradicen una medición o una orden del dueño. Se reenciende solo si la prueba de memoria D6 lo justifica,
# y arreglado (BM25, umbral; D5).
MEMORY_AUTO_RECALL = False

# U4 (SPEC §0.5, §7.1 a2): el matcher de `settings.json` antes de ampliarlo. Una herramienta de Claude Code que no
# esté aquí para su evento llega solo por el matcher amplio y va EN SOMBRA: se evalúan las guardas, se fuerza ALLOW
# y se anota en `state_root/shadow/matcher_wide.jsonl` lo que se habría decidido (herramienta, guarda, decisión,
# latencia). Excepciones medidas y deseadas: ninguna. Salen de la sombra cuando la latencia y los disparos lo
# justifiquen, con su ficha SIM.
LEGACY_MATCHER: dict[EventType, frozenset[str]] = {
    EventType.PRE_TOOL: frozenset({"Read", "Bash", "PowerShell", "Write", "Edit", "MultiEdit", "NotebookEdit", "Monitor"}),
    EventType.POST_TOOL: frozenset({"Bash", "PowerShell", "Edit", "Write", "NotebookEdit"}),
}


def agency_enabled() -> bool:
    """C2: la compactación Agency de PostToolUse solo corre con `HARNESS_AGENCY=1`."""
    return os.environ.get("HARNESS_AGENCY", "").strip() == "1"


def _matcher_wide_shadowed(event_type: EventType, runtime_name: str, tool_name: str) -> bool:
    legacy = LEGACY_MATCHER.get(event_type)
    return legacy is not None and runtime_name == "claude-code" and bool(tool_name) and tool_name not in legacy


def _append_matcher_shadow(path: Path | None, event_name: str, event: Any, report: Any) -> None:
    if path is None:
        return
    try:
        rec = {
            "ts": time.time(),
            "event": event_name,
            "tool": event.tool_name,
            "session_id": event.session_id,
            "would_decide": report.final_decision.name,
            "total_ms": round(float(report.total_ms), 3),
            "guards": [
                {
                    "guard": d.guard_id,
                    "decision": d.decision.name,
                    "ms": round(float(d.duration_ms), 3),
                    **({"reason": d.reason[:200]} if d.reason and d.decision is not DecisionKind.ALLOW else {}),
                }
                for d in report.decisions
            ],
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001  (la sombra nunca cambia la respuesta)
        pass


# `ask` en un runtime sin plantilla `ask` (Antigravity, el genérico): no hay a quién preguntar, así que se niega y
# se dice quién puede hacerlo. Nunca se deja pasar como `allow`.
ASK_UNSUPPORTED_SUFFIX = (
    "This runtime cannot ask the person to confirm: the person has to run it from their own terminal."
)


def _render_template(node: Any, reason: str, event: str = "") -> Any:
    """Rellena `{reason}` y `{event}` (el nombre del evento tal como lo llama el runtime) en una plantilla."""
    if isinstance(node, str):
        return node.replace("{reason}", reason).replace("{event}", event)
    if isinstance(node, dict):
        return {k: _render_template(v, reason, event) for k, v in node.items()}
    if isinstance(node, list):
        return [_render_template(v, reason, event) for v in node]
    return deepcopy(node)


# Claude Code descarta un `hookSpecificOutput` sin `hookEventName` (visto en vivo el 2026-11-30).
_CLAUDE_EVENT_NAMES: dict[EventType, str] = {
    EventType.PRE_TOOL: "PreToolUse",
    EventType.POST_TOOL: "PostToolUse",
    EventType.PRE_PROMPT: "UserPromptSubmit",
    EventType.SESSION_START: "SessionStart",
    EventType.PRE_COMPACT: "PreCompact",
    EventType.STOP: "Stop",
    EventType.SESSION_END: "SessionEnd",
}


def resolve_event_template(
    tmpl: dict[str, Any],
    event_name: str,
    event_type: EventType | None = None,
) -> dict[str, Any]:
    """Combina las plantillas por evento (`by_event`) con los valores base de `response_template`."""
    by_event = tmpl.get("by_event")
    if not isinstance(by_event, dict):
        return tmpl
    ev_tmpl = None
    for candidate in (event_name, event_type.value if event_type is not None else ""):
        if candidate and isinstance(by_event.get(candidate), dict):
            ev_tmpl = by_event[candidate]
            break
    if not isinstance(ev_tmpl, dict):
        return tmpl
    merged = dict(tmpl)
    merged.update(ev_tmpl)
    if isinstance(tmpl.get("exit_codes"), dict) and isinstance(ev_tmpl.get("exit_codes"), dict):
        codes = dict(tmpl["exit_codes"])
        codes.update(ev_tmpl["exit_codes"])
        merged["exit_codes"] = codes
    return merged


def _runtime_event_name(event_type: EventType, payload: dict[str, Any], driver: DriverSpec | None) -> str:
    name = str(payload.get("hook_event_name") or "").strip()
    if name:
        return name
    if driver is not None:
        for raw_name, mapped in driver.event_map.items():
            if mapped == event_type.value:
                return raw_name
    return _CLAUDE_EVENT_NAMES.get(event_type, event_type.value)


def handle_runtime_event(
    runtime: RuntimeKind | str,
    event_type: EventType,
    payload: dict[str, Any],
    registry: GuardRegistry,
    *,
    cache_dir: Path | None = None,
    max_output_chars: int = 2400,
    driver: DriverSpec | None = None,
    drivers_dir: Path | None = None,
    trust_tier: str = "trusted_local",
    memory_store: MemoryStore | None = None,
    memory_auto_recall: bool | None = None,
    recall_max_tokens: int = 150,
    checkpoint_store: CheckpointStore | None = None,
    compiled_permissions_path: Path | None = None,
    continuity_store: SessionContinuityStore | None = None,
    tablero_brief: Callable[[str, str], str] | None = None,
    master_watch: Callable[[EventType, str, str, str], str] | None = None,
    cierre_registrar: Callable[[str, str, dict[str, Any]], Any] | None = None,
    veto_reminder: Callable[[EventType, str], str] | None = None,
    turn_recorder: Callable[[dict[str, Any]], Any] | None = None,
    session_reconciler: Callable[[dict[str, Any]], Any] | None = None,
    refs_watcher: Callable[..., Any] | None = None,
    matcher_shadow_path: Path | None = None,
    decision_sink: Callable[[Any, Any, dict[str, Any]], Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Normaliza evento vía `DriverSpec`, corre guardas y formatea la respuesta sin bifurcaciones."""
    resolved_driver = driver
    if resolved_driver is None:
        d_dir = (
            Path(drivers_dir)
            if drivers_dir is not None
            else core_drivers_dir(code_root_of_package())
        )
        if d_dir.is_dir():
            resolved_driver = resolve_driver(runtime, d_dir)

    if resolved_driver is not None:
        event = normalize_event(resolved_driver, event_type, payload, trust_tier=trust_tier)
    elif runtime is RuntimeKind.CLAUDE_CODE:
        event = from_claude_payload(event_type, payload, trust_tier=trust_tier)
    elif runtime is RuntimeKind.ANTIGRAVITY:
        event = from_antigravity_payload(event_type, payload, trust_tier=trust_tier)
    else:
        raise ValueError(f"Unsupported runtime or driver: {runtime!r}")

    if event_type is EventType.PRE_TOOL and not str(event.tool_name or "").strip():
        # C1: un PreToolUse sin nombre de herramienta no puede evaluarse y antes salía ALLOW sin pasar por guarda
        # alguna. El puente promete fallo cerrado; los demás eventos no se tocan.
        runtime_label = str(getattr(event.runtime, "value", event.runtime))
        where = "toolCall.name" if runtime_label == "antigravity" else "tool_name"
        reason = f"PreToolUse without {where}: it is not known which tool runs, so it is denied"
        event_name = _runtime_event_name(event_type, payload, resolved_driver)
        if resolved_driver is not None:
            tmpl = resolve_event_template(resolved_driver.response_template, event_name, event_type)
            body = _render_template(dict(tmpl.get("deny") or {}), reason, event_name)
            return int(dict(tmpl.get("exit_codes") or {}).get("deny", 2)), body
        if runtime is RuntimeKind.CLAUDE_CODE:
            return 2, {
                "hookSpecificOutput": {
                    "hookEventName": event_name,
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        return 0, {"decision": "deny", "reason": reason}

    if (
        turn_recorder is not None
        and event_type is EventType.PRE_PROMPT
        and str(getattr(event.runtime, "value", event.runtime)) == "claude-code"
    ):
        # G11 en sombra: solo sesiones de Claude Code; Antigravity nunca registra turnos (su `lastUserInput` no
        # distingue al dueño). Una captura rota nunca cambia la respuesta del hook.
        try:
            turn_recorder(payload)
        except Exception:  # noqa: BLE001
            pass

    if (
        session_reconciler is not None
        and event_type is EventType.SESSION_START
        and str(getattr(event.runtime, "value", event.runtime)) == "claude-code"
    ):
        try:
            session_reconciler(payload)
        except Exception:  # noqa: BLE001
            pass

    if (
        refs_watcher is not None
        and event_type in (EventType.PRE_TOOL, EventType.POST_TOOL)
        and event.tool_name in ("Bash", "PowerShell")
        and event.cwd.strip()
        and str(getattr(event.runtime, "value", event.runtime)) in ("claude-code", "antigravity")
    ):
        # F8 (efectos) en sombra: huella de refs antes y después. Sombra estricta: nunca cambia la respuesta.
        try:
            refs_watcher(
                "pre" if event_type is EventType.PRE_TOOL else "post",
                payload,
                event.cwd,
                str(event.tool_input.get("command") or ""),
                event.session_id,
                event.tool_name,
            )
        except Exception:  # noqa: BLE001
            pass

    report = registry.evaluate(event)
    runtime_name = str(getattr(event.runtime, "value", event.runtime))
    wide_shadow = _matcher_wide_shadowed(event_type, runtime_name, event.tool_name)
    if decision_sink is not None:
        # A3: una fila por guarda (decision_id, guard_id, decision, session_id) sin texto. Nunca cambia la respuesta.
        try:
            decision_sink(
                event, report, {"shadow": wide_shadow, "event_name": _runtime_event_name(event_type, payload, resolved_driver)}
            )
        except Exception:  # noqa: BLE001
            pass
    if wide_shadow:
        shadow_event_name = _runtime_event_name(event_type, payload, resolved_driver)
        _append_matcher_shadow(matcher_shadow_path, shadow_event_name, event, report)
        if resolved_driver is not None:
            tmpl = resolve_event_template(resolved_driver.response_template, shadow_event_name, event_type)
            body = _render_template(dict(tmpl.get("allow") or {}), "", shadow_event_name)
            return int(dict(tmpl.get("exit_codes") or {}).get("allow", 0)), body
        return 0, {}
    reasons = [d.reason for d in report.decisions if d.reason]
    joined_reason = "\n".join(reasons)

    recall_on = MEMORY_AUTO_RECALL if memory_auto_recall is None else memory_auto_recall
    if (
        event_type is EventType.PRE_PROMPT
        and recall_on
        and memory_store is not None
        and report.final_decision is not DecisionKind.DENY
        and event.prompt.strip()
    ):
        hits = memory_store.search(event.prompt, limit=4)
        snippet = format_recall_snippet(hits, max_tokens=recall_max_tokens)
        if snippet:
            joined_reason = f"{joined_reason}\n{snippet}".strip() if joined_reason else snippet

    if (
        veto_reminder is not None
        and event_type in (EventType.SESSION_START, EventType.PRE_PROMPT)
        and report.final_decision is not DecisionKind.DENY
    ):
        try:
            veto_txt = veto_reminder(event_type, event.session_id)
        except Exception:  # noqa: BLE001 - un recordatorio roto nunca tumba el hook
            veto_txt = ""
        if veto_txt:
            joined_reason = f"{joined_reason}\n{veto_txt}".strip() if joined_reason else veto_txt

    cont_brief_injected = False
    try:
        non_interactive = is_non_interactive_session()
    except Exception:  # noqa: BLE001 - la senal rota se trata como interactiva
        non_interactive = False
    if non_interactive:
        continuity_store = None
    if not non_interactive and report.final_decision is not DecisionKind.DENY and event.cwd.strip():
        # Tablero (`[board]`): el brief de la foto en SessionStart y una línea en cierres.jsonl en Stop/SessionEnd. Un
        # fallo de cualquiera de los dos nunca cambia la respuesta del gancho.
        if tablero_brief is not None and event_type is EventType.SESSION_START:
            try:
                tab_txt = tablero_brief(event.cwd, event.session_id)
            except Exception:  # noqa: BLE001
                tab_txt = ""
            if tab_txt:
                joined_reason = f"{joined_reason}\n{tab_txt}".strip() if joined_reason else tab_txt
                cont_brief_injected = True
        elif cierre_registrar is not None and event_type in (EventType.STOP, EventType.SESSION_END):
            try:
                cierre_registrar(event.cwd, event.session_id, payload)
            except Exception:  # noqa: BLE001
                pass
        # SIM-031: qué entró a la rama principal. Dentro de un subagente no: gastaría el aviso sin que lo vea la sesión.
        if (
            master_watch is not None
            and event_type in (EventType.SESSION_START, EventType.PRE_PROMPT, EventType.POST_TOOL)
            and not payload.get("agent_id")
        ):
            try:
                mw_txt = master_watch(event_type, event.cwd, event.session_id, str(event.tool_input.get("command") or ""))
            except Exception:  # noqa: BLE001 - un aviso roto nunca cambia la respuesta del gancho
                mw_txt = ""
            if mw_txt:
                joined_reason = f"{joined_reason}\n{mw_txt}".strip() if joined_reason else mw_txt
    if continuity_store is not None and report.final_decision is not DecisionKind.DENY and event.cwd.strip():
        c_proj, c_branch = resolve_project_branch(event.cwd)
        if event_type is EventType.SESSION_START:
            brief = continuity_store.format_startup_brief(
                c_proj,
                c_branch,
                current_session_id=event.session_id,
                max_tokens=250,
            )
            if brief:
                joined_reason = f"{joined_reason}\n{brief}".strip() if joined_reason else brief
                cont_brief_injected = True
        elif event_type is EventType.PRE_PROMPT and event.prompt.strip():
            prev_hits = continuity_store.search(
                event.prompt,
                project=c_proj,
                exclude_session_id=event.session_id,
                limit=2,
            )
            strong_hits = [(e, s) for e, s in prev_hits if s >= 2.0]
            if strong_hits:
                cross_txt = continuity_store.format_cross_session_hits(strong_hits, max_tokens=110)
                if cross_txt:
                    joined_reason = f"{joined_reason}\n{cross_txt}".strip() if joined_reason else cross_txt
            continuity_store.record_prompt(
                c_proj,
                c_branch,
                str(getattr(event.runtime, "value", event.runtime)),
                event.session_id,
                event.prompt,
                transcript_path=str(payload.get("transcript_path") or ""),
            )
        elif event_type is EventType.POST_TOOL:
            rt_name = str(getattr(event.runtime, "value", event.runtime))
            if event.tool_name in ("Write", "Edit", "MultiEdit"):
                raw_args = (payload.get("toolCall") or {}).get("args") if isinstance(payload.get("toolCall"), dict) else {}
                fp = str(
                    event.tool_input.get("file_path")
                    or event.tool_input.get("Path")
                    or (raw_args.get("file_path") if isinstance(raw_args, dict) else "")
                    or ""
                )
                continuity_store.record_edit(
                    c_proj,
                    c_branch,
                    rt_name,
                    event.session_id,
                    fp,
                )
            elif event.tool_name in ("Bash", "PowerShell", "Monitor"):
                raw_out_cont = extract_tool_output(resolved_driver, payload)
                continuity_store.record_verify(
                    c_proj,
                    c_branch,
                    rt_name,
                    event.session_id,
                    str(event.tool_input.get("command") or ""),
                    raw_out_cont,
                )
        elif event_type in (EventType.STOP, EventType.SESSION_END):
            continuity_store.finalize_session(
                c_proj,
                c_branch,
                str(getattr(event.runtime, "value", event.runtime)),
                event.session_id,
                cwd=event.cwd,
                transcript_path=str(payload.get("transcript_path") or ""),
                checkpoint_store=checkpoint_store,
            )

    if (
        event_type is EventType.SESSION_START
        and not cont_brief_injected
        and checkpoint_store is not None
        and report.final_decision is not DecisionKind.DENY
        and event.cwd.strip()
    ):
        proj, branch = resolve_project_branch(event.cwd)
        cp = checkpoint_store.load(proj, branch)
        if cp is not None:
            handoff_line = f"[handoff {proj}@{branch}] {cp.summary} | Siguiente: {cp.next_step}"
            joined_reason = f"{joined_reason}\n{handoff_line}".strip() if joined_reason else handoff_line

    if (
        event_type in (EventType.STOP, EventType.SESSION_END)
        and checkpoint_store is not None
        and report.final_decision is not DecisionKind.DENY
        and isinstance(payload.get("handoff"), dict)
    ):
        h = payload["handoff"]
        proj, branch = resolve_project_branch(event.cwd or str(Path.cwd()))
        checkpoint_store.save(
            SessionCheckpoint(
                project=str(h.get("project") or proj),
                branch=str(h.get("branch") or branch),
                session_id=str(h.get("session_id") or payload.get("session_id") or "session"),
                summary=str(h.get("summary") or "").strip(),
                next_step=str(h.get("next_step") or "").strip(),
                pending_tasks=tuple(str(x) for x in (h.get("pending_tasks") or ())),
            )
        )

    if event_type is EventType.PRE_COMPACT and report.final_decision is not DecisionKind.DENY:
        constraints = extract_side_constraints(
            event.cwd,
            compiled_permissions_path=compiled_permissions_path,
        )
        if constraints:
            joined_reason = f"{joined_reason}\n{constraints}".strip() if joined_reason else constraints

    compaction_meta: dict[str, Any] | None = None
    if event_type is EventType.POST_TOOL and cache_dir is not None and agency_enabled():
        # C2: Claude Code no lee la clave `agency`, así que compactar solo acumulaba ficheros. Apagado por defecto
        # (SPEC B08); `HARNESS_AGENCY=1` lo reenciende, con retención de `cache/outputs`.
        raw_out = extract_tool_output(resolved_driver, payload)
        if len(raw_out) > max_output_chars:
            compacted = compact_tool_output(
                raw_out,
                cache_dir=cache_dir,
                label=event.tool_name or "tool",
                max_chars=max_output_chars,
            )
            compaction_meta = {
                "compacted_output": compacted.text,
                "artifact_path": str(compacted.artifact_path) if compacted.artifact_path else None,
                "saved_chars": compacted.saved_chars,
            }
            prune_outputs_cache(cache_dir)

    event_name = _runtime_event_name(event_type, payload, resolved_driver)
    if event_type is EventType.STOP and (payload.get("continuationActive") or payload.get("stop_hook_active")):
        if resolved_driver is not None:
            tmpl = resolve_event_template(resolved_driver.response_template, event_name, event_type)
            exit_codes = dict(tmpl.get("exit_codes") or {})
            return int(exit_codes.get("allow", 0)), _render_template(dict(tmpl.get("allow") or {}), "", event_name)
        return 0, {}
    if resolved_driver is not None:
        tmpl = resolve_event_template(resolved_driver.response_template, event_name, event_type)
        exit_codes = dict(tmpl.get("exit_codes") or {})
        dec = report.final_decision
        if dec is DecisionKind.ASK and isinstance(tmpl.get("ask"), dict):
            body = _render_template(dict(tmpl["ask"]), joined_reason, event_name)
            return int(exit_codes.get("ask", 0)), body
        if dec in (DecisionKind.DENY, DecisionKind.ASK):
            reason = f"{joined_reason}\n{ASK_UNSUPPORTED_SUFFIX}" if dec is DecisionKind.ASK else joined_reason
            body = _render_template(dict(tmpl.get("deny") or {}), reason, event_name)
            return int(exit_codes.get("deny", 2)), body
        if joined_reason:
            body = _render_template(dict(tmpl.get("warn") or {}), joined_reason, event_name)
            exit_code = int(exit_codes.get("warn", 0))
        else:
            body = _render_template(dict(tmpl.get("allow") or {}), "", event_name)
            exit_code = int(exit_codes.get("allow", 0))
        if compaction_meta is not None:
            body["agency"] = compaction_meta
        return exit_code, body

    if runtime is RuntimeKind.CLAUDE_CODE:
        if report.final_decision is DecisionKind.ASK:
            return 0, {
                "hookSpecificOutput": {
                    "hookEventName": event_name,
                    "permissionDecision": "ask",
                    "permissionDecisionReason": joined_reason,
                }
            }
        if report.final_decision is DecisionKind.DENY:
            return 2, {
                "hookSpecificOutput": {
                    "hookEventName": event_name,
                    "permissionDecision": "deny",
                    "permissionDecisionReason": joined_reason,
                }
            }
        body = {}
        if joined_reason:
            body["hookSpecificOutput"] = {"hookEventName": event_name, "additionalContext": joined_reason}
        if compaction_meta is not None:
            body["agency"] = compaction_meta
        return 0, body

    if report.final_decision is DecisionKind.ASK:
        return 0, {"decision": "deny", "reason": f"{joined_reason}\n{ASK_UNSUPPORTED_SUFFIX}"}
    if report.final_decision is DecisionKind.DENY:
        return 0, {"decision": "deny", "reason": joined_reason}
    resp: dict[str, Any] = {"decision": "allow"}
    if joined_reason:
        resp["systemMessage"] = joined_reason
    if compaction_meta is not None:
        resp["agency"] = compaction_meta
    return 0, resp
