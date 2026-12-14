"""Camino del hook (`harness hook <runtime> <evento>`), separado de `__main__` para un arranque en frio corto.

Cada llamada a herramienta lanza este camino en un proceso nuevo: importar aqui solo lo que el hook usa
(y no el CLI entero) baja el coste de arranque. `harness.__main__` reexporta estos nombres.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from harness.context.continuity import SessionContinuityStore
from harness.context.memory import MemoryStore
from harness.execution.checkpoint import CheckpointStore
from harness.execution.config import ConfigError, config_file_path, load_overlay
from harness.execution.paths import code_root_of_package, core_drivers_dir, resolve_paths
from harness.governance import decision_log
from harness.governance.bridge import MEMORY_AUTO_RECALL, handle_runtime_event, resolve_event_template
from harness.governance.guards import build_default_registry, credentials_guard
from harness.governance.owner import OwnerStore, VetoReminder, owner_veto_fields, owner_vetos_path
from harness.governance.owner_turns import capture_turn, owner_turns_path, reconcile_session
from harness.governance.refs_watch import RefsWatcher
from harness.governance.registry import EvaluationReport
from harness.lifecycle.plugins import broken_plugin_reason, register_plugins
from harness.observability.telemetry import GuardMetricEvent, TelemetryStore
from harness.tools.deploy import AdapterTarget, deploy_namespace, load_deploy_targets
from harness.tools.events import (
    DecisionKind,
    EventType,
    GuardDecision,
    normalize_event,
    resolve_driver,
    resolve_event_type,
)


def _load_adapter_targets(home: Path | None = None, *, paths=None, namespace: str | None = None) -> list[AdapterTarget]:
    """Destinos de `deploy` del núcleo (`adapter_dirs()[0]`); las entradas `AGENTS.md` salen de `agents_md_out()`."""
    paths = paths if paths is not None else resolve_paths()
    adapters_dir = paths.adapter_dirs()[0]
    base_home = Path(home) if home is not None else Path.home()
    return load_deploy_targets(
        adapters_dir, base_home, drivers_dir=core_drivers_dir(paths.code_root), agents_md=paths.agents_md_out(),
        namespace=namespace,
    )


def _deployed_paths(paths, home: Path | None = None) -> list[Path]:
    """Lo desplegado de todas las capas (`adapter_dirs()`) y `~/.harness/config.toml`: la autoprotección del hook lo
    cubre entero. La config (capa y perfil) es decisión de la persona (C12): el agente no la escribe."""
    base_home = Path(home) if home is not None else Path.home()
    ns = deploy_namespace(paths.overlay_root)  # de la capa de `paths`: el hook no relee la config en cada llamada
    dests: list[Path] = [t.destination for t in _load_adapter_targets(base_home, paths=paths, namespace=ns)]
    for extra in paths.adapter_dirs()[1:]:
        for t in load_deploy_targets(extra, base_home, drivers_dir=extra / "drivers", namespace=ns):
            if t.destination not in dests:
                dests.append(t.destination)
    config = config_file_path() if home is None else base_home / config_file_path().relative_to(Path.home())
    if config not in dests:
        dests.append(config)
    return dests



def _resolve_active_repo_root(payload: dict) -> Path | None:
    """Resuelve la raíz git o carpeta del `cwd` recibido en payload (o None si falta)."""
    raw_cwd = str(payload.get("cwd") or "").strip()
    if not raw_cwd:
        ws = payload.get("workspacePaths")
        if isinstance(ws, list) and ws:
            raw_cwd = str(ws[0] or "").strip()
    if not raw_cwd:
        return None
    cwd_path = Path(raw_cwd)
    if not cwd_path.exists():
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(cwd_path), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2,
            check=False,
        )
        out = (proc.stdout or "").strip()
        if proc.returncode == 0 and out:
            top = Path(out)
            if top.exists():
                return top.resolve()
    except (OSError, subprocess.SubprocessError):
        pass
    return cwd_path.resolve()


def _render_hook_template(template: Any, reason: str, event: str = "") -> Any:
    from harness.governance.bridge import _render_template

    return _render_template(template, reason, event)


def _hook_reason(resp: dict) -> str:
    hso = resp.get("hookSpecificOutput") or {}
    return str(hso.get("permissionDecisionReason") or resp.get("reason") or resp.get("stopReason") or "")


def _hook_failure(runtime_arg: str, event_arg: str, reason: str, drivers_dir: Path | None) -> int:
    """El hook no pudo evaluar el evento (debate P1).

    Solo un evento CONOCIDO y distinto de PreTool deja pasar con aviso: denegar un Stop haría que el agente
    no pueda parar, y denegar un PrePrompt dejaría al dueño sin poder hablarle a la sesión. PreTool y
    cualquier evento que no se pueda resolver (un typo en settings.json, un driver nuevo) fallan cerrado.
    """
    driver = None
    try:
        driver = resolve_driver(runtime_arg, drivers_dir or core_drivers_dir(resolve_paths().code_root))
    except Exception:  # noqa: BLE001
        driver = None
    try:
        ev_type: EventType | None = resolve_event_type(driver, event_arg)
    except Exception:  # noqa: BLE001
        ev_type = None
    if ev_type is not None and ev_type is not EventType.PRE_TOOL:
        print(f"[harness] warning: {reason}; the event {event_arg} goes on without guards", file=sys.stderr)
        return 0
    print(f"[harness] blocked: {reason}", file=sys.stderr)
    if driver is None:
        return 2
    tmpl = resolve_event_template(driver.response_template, event_arg, ev_type)
    template = tmpl.get("deny") or {"decision": "deny", "reason": "{reason}"}
    print(json.dumps(_render_hook_template(template, reason, event_arg), ensure_ascii=False))
    return int((tmpl.get("exit_codes") or {}).get("deny", 2))


def hook_response_decision(code: int, resp: dict) -> DecisionKind:
    """Decisión que un hook comunicó: la lee igual el telemetría de `_cmd_hook` y el ejecutor de conformidad."""
    is_deny = code == 2 or resp.get("decision") == "deny" or resp.get("terminationBehavior") == "terminate"
    if not is_deny and (resp.get("hookSpecificOutput") or {}).get("permissionDecision") == "ask":
        return DecisionKind.ASK
    is_warn = bool(
        (resp.get("hookSpecificOutput") or {}).get("additionalContext")
        or resp.get("systemMessage")
        or resp.get("injectSteps")
        or (resp.get("decision") in ("allow", "continue") and resp.get("reason"))
        or (resp.get("decision") == "warn")
    )
    return DecisionKind.DENY if is_deny else (DecisionKind.WARN if is_warn else DecisionKind.ALLOW)


def _registry_for_payload(
    payload: dict,
    paths,
    owner: OwnerStore,
    *,
    vetos_path: Path | None = None,
    driver=None,
    plugin_failures: list | None = None,
    all_profiles: bool = False,
    ram_probe=None,
    overlay=None,
):
    """Registro de guardas del hook real para un payload. La conformidad lo reutiliza con otra ruta de vetos.

    Las guardas de la base se filtran por `paths.profile` (C12). Las mediciones (conformidad, banco de fp, cobertura)
    pasan `all_profiles=True`: miden cada guarda de la base, no el perfil de la máquina en la que corren.

    Los plugins de la capa (C4) registran sus guardas solo si la llamada cae dentro de sus workspaces; con `driver`,
    la herramienta y sus argumentos se leen normalizados (cualquier runtime). Los que no cargan van a `plugin_failures`.
    `ram_probe` fija la RAM libre que ven los plugins: el banco la declara por caso para medir igual en cualquier PC.
    `overlay`, la config de la capa si quien llama ya la leyó.
    """
    compiled_dir = paths.compiled_dir()
    active_repo = _resolve_active_repo_root(payload)
    if paths.overlay_root is not None:
        overlay = overlay or load_overlay(paths.overlay_root)
    reg = build_default_registry(
        owner_store=owner,
        deployed_paths=_deployed_paths(paths),
        repo_root=active_repo,
        code_root=paths.code_root,
        compiled_policy_dir=compiled_dir if compiled_dir.is_dir() else None,
        state_root=paths.state_root,
        enable_ola2_guards=True,
        enable_resilience_guards=True,
        owner_vetos_path=vetos_path if vetos_path is not None else owner_vetos_path(),
        # C12: solo las de la base del perfil activo; las siempre activas y las de capa, siempre
        profile=None if all_profiles else paths.profile,
        protected_files=[(r.label, r.pattern) for r in overlay.protected_files] if overlay is not None else (),
        undeclared_packages=overlay.undeclared_packages if overlay is not None else "ask",
        owner_veto_fields=overlay.owner.veto_fields if overlay is not None else None,
        memory_paths=overlay.memory.paths if overlay is not None else None,
        memory_commands=overlay.memory.commands if overlay is not None else None,
    )
    if paths.overlay_root is not None:
        tool_name = tool_input = cwd = None
        if driver is not None:
            ev = normalize_event(driver, EventType.PRE_TOOL, payload)
            tool_name, tool_input, cwd = ev.tool_name, ev.tool_input, ev.cwd
        failures = register_plugins(
            reg, payload, paths=paths, overlay_config=overlay, active_repo=active_repo,
            tool_name=tool_name, tool_input=tool_input, cwd=cwd, ram_probe=ram_probe,
        )
        if plugin_failures is not None:
            plugin_failures.extend(failures)
    return reg


PLUGIN_FAIL_CLOSED_ID = "plugin_fail_closed"
BROKEN_CONFIG_ID = "broken_config"
HOOK_INTERNAL_ERROR_ID = "hook_internal_error"
# Negativas del hook fuera del registro de guardas, siempre activas (C12): id -> función que niega. Una negativa
# nueva entra aquí y en `knowledge/profiles.md`; `test_profiles_table_complete` falla si falta en cualquiera.
HOOK_DENIALS: dict[str, str] = {
    PLUGIN_FAIL_CLOSED_ID: "plugin_fail_closed",
    BROKEN_CONFIG_ID: "_hook_with_broken_config",
    HOOK_INTERNAL_ERROR_ID: "_hook_failure",
}


def plugin_fail_closed(
    driver, event_arg: str, ev_type: EventType, payload: dict, failures: list, *, decision_sink=None,
) -> tuple[int, dict, str] | None:
    """C4: si un plugin de esta llamada no cargó y la herramienta escribe o ejecuta, la respuesta `deny` del driver.

    La usan el hook en vivo, la conformidad y el banco de fp, así deciden igual. Con `decision_sink` deja la fila
    (`guard_id = plugin_fail_closed`) como cualquier guarda; registrar nunca cambia la decisión."""
    if ev_type is not EventType.PRE_TOOL or not failures:
        return None
    event = normalize_event(driver, ev_type, payload)
    reason = broken_plugin_reason(failures, event.tool_name)
    if reason is None:
        return None
    if decision_sink is not None:
        report = EvaluationReport(DecisionKind.DENY, (GuardDecision(PLUGIN_FAIL_CLOSED_ID, DecisionKind.DENY, reason),), 0.0)
        try:
            decision_sink(event, report, {"event_name": event_arg})
        except Exception:  # noqa: BLE001
            pass
    code, resp = _deny_response(driver, event_arg, ev_type, reason)
    return code, resp, reason


# Fail-closed: con la config rota solo pasan las lecturas conocidas y el diagnóstico; todo lo demás
# (escrituras, comandos, herramientas MCP o desconocidas) se niega.
_CONFIG_READ_TOOLS = frozenset({
    "Read", "View", "read_file", "Grep", "Glob", "LS", "NotebookRead",
    "view_file", "list_dir", "grep_search", "find_by_name",
})
_CONFIG_SHELL_TOOLS = frozenset({"Bash", "PowerShell", "BashOutput", "Shell"})
# Solo los dos subcomandos que leen: sin cadenas (`;`, `&&`, `|`) ni argumentos extra.
_CONFIG_DIAG_CMD = re.compile(
    r"\s*(?:(?:py|python3?)(?:\.exe)?\s+(?:-X\s+utf8\s+)?-m\s+harness|harness)\s+config\s+(?:show|check)\s*"
)


def _broken_config_decision(payload: dict) -> bool:
    """True si, con la config rota, hay que negar esta llamada (escrituras y comandos salvo el diagnóstico)."""
    tool = str(payload.get("tool_name") or "")
    if tool in _CONFIG_READ_TOOLS:
        return False
    if tool in _CONFIG_SHELL_TOOLS:
        tool_input = payload.get("tool_input")
        command = str(tool_input.get("command") or "") if isinstance(tool_input, dict) else ""
        return _CONFIG_DIAG_CMD.fullmatch(command) is None
    return True


def _hook_with_broken_config(runtime_arg: str, event_arg: str, exc: ConfigError, drivers_dir: Path | None) -> int:
    """Config rota (C1): niega escrituras y comandos salvo `harness config show|check`; deja pasar las lecturas que
    `credentials_guard` deja pasar.

    Sin config no se sabe dónde está la capa: los drivers salen del núcleo (`code_root`).
    """
    raw_stdin = sys.stdin.read().strip()
    try:
        payload = json.loads(raw_stdin) if raw_stdin else {}
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    d_dir = drivers_dir or core_drivers_dir(code_root_of_package())
    driver = resolve_driver(runtime_arg, d_dir)
    if driver is None:
        print(f"[harness] blocked: unknown driver {runtime_arg!r}", file=sys.stderr)
        return 2
    ev_type = resolve_event_type(driver, event_arg)
    if ev_type is not EventType.PRE_TOOL or not _broken_config_decision(payload):
        if ev_type is not EventType.PRE_TOOL:
            print(f"[harness] warning: {exc}; the event {event_arg} goes on without guards", file=sys.stderr)
            return 0
        decision = credentials_guard(normalize_event(driver, ev_type, payload))
        return 0 if decision.decision is DecisionKind.ALLOW else _emit_deny(driver, event_arg, ev_type, decision.reason)
    reason = f"{exc}. Fix the config (harness config check) before you write or run commands."
    return _emit_deny(driver, event_arg, ev_type, reason)


def _deny_response(driver, event_arg: str, ev_type: EventType, reason: str) -> tuple[int, dict]:
    """(código, cuerpo) de la plantilla `deny` del driver para `reason`."""
    tmpl = resolve_event_template(driver.response_template, event_arg, ev_type)
    template = tmpl.get("deny") or {"decision": "deny", "reason": "{reason}"}
    return int((tmpl.get("exit_codes") or {}).get("deny", 2)), _render_hook_template(template, reason, event_arg)


def _emit_deny(driver, event_arg: str, ev_type: EventType, reason: str) -> int:
    """Niega sin pasar por las guardas (config rota): plantilla `deny` del driver y motivo en stderr."""
    print(f"[harness] blocked: {reason}", file=sys.stderr)
    code, resp = _deny_response(driver, event_arg, ev_type, reason)
    print(json.dumps(resp, ensure_ascii=False))
    return code


# `harness.context` se importa dentro: sin `[board]` ni `[watch]`, el gancho no paga ni el import.

def _board_hooks(board, ev_type: EventType):
    """`(brief, registrar)` de `[board]` para este evento; `None` el que no toca."""
    if board is None or ev_type not in (EventType.SESSION_START, EventType.STOP, EventType.SESSION_END):
        return None, None
    if ev_type is EventType.SESSION_START:
        from harness.context import tablero_brief

        lanzar = (lambda: tablero_brief.lanzar_generar(board.refresh, board.refresh_cwd)) if board.refresh else None
        return (lambda cwd, sid: tablero_brief.brief(cwd, sid, lanzar=lanzar, ver=board.view_command)), None
    from harness.context import cierres

    return None, lambda cwd, sid, pl: cierres.registrar(cwd, sid, pl, patron_espera=board.waiting_pattern)


_WATCH_EVENTS = {EventType.SESSION_START: "inicio", EventType.PRE_PROMPT: "mensaje", EventType.POST_TOOL: "herramienta"}


def _watch_hook(watch, ev_type: EventType, state_root: Path):
    """El aviso de la rama principal (`[watch]`) para este evento, o `None`."""
    if watch is None or ev_type not in _WATCH_EVENTS:
        return None
    from harness.context import master_watch

    return lambda ev, cwd, sid, cmd: master_watch.aviso(
        _WATCH_EVENTS[ev], cwd, sid, cmd, state_root=state_root, watch=watch)


def _cmd_hook_safe(
    runtime_arg: str,
    event_arg: str,
    *,
    trust_tier: str = "trusted_local",
    drivers_dir: Path | None = None,
) -> int:
    """Envuelve `_cmd_hook`: ninguna excepción puede convertirse en un rc=1 que deje pasar la herramienta."""
    try:
        return _cmd_hook(runtime_arg, event_arg, trust_tier=trust_tier, drivers_dir=drivers_dir)
    except Exception as exc:  # noqa: BLE001  (no BaseException: SystemExit y KeyboardInterrupt siguen su curso)
        return _hook_failure(
            runtime_arg, event_arg, f"hook: invalid input or internal error ({type(exc).__name__}: {exc})"[:300],
            drivers_dir,
        )


def _cmd_hook(
    runtime_arg: str,
    event_arg: str,
    *,
    trust_tier: str = "trusted_local",
    drivers_dir: Path | None = None,
) -> int:
    try:
        paths = resolve_paths()
    except ConfigError as exc:
        return _hook_with_broken_config(runtime_arg, event_arg, exc, drivers_dir)
    d_dir = drivers_dir or core_drivers_dir(paths.code_root)
    driver = resolve_driver(runtime_arg, d_dir)
    if driver is None:
        print(json.dumps({"error": f"Unknown driver: {runtime_arg}"}))
        print(f"[harness] blocked: unknown driver {runtime_arg!r}", file=sys.stderr)
        return 2

    ev_type = resolve_event_type(driver, event_arg)
    raw_stdin = sys.stdin.read().strip()
    payload = json.loads(raw_stdin) if raw_stdin else {}
    if not isinstance(payload, dict):
        raise ValueError(f"the payload is not a JSON object ({type(payload).__name__})")

    owner = OwnerStore(paths.state_root / "owner")
    compiled_dir = paths.compiled_dir()
    plugin_failures: list = []
    overlay = load_overlay(paths.overlay_root) if paths.overlay_root is not None else None
    reg = _registry_for_payload(payload, paths, owner, driver=driver, plugin_failures=plugin_failures, overlay=overlay)
    # C4: un plugin caído deja sin sus guardas; dentro de su workspace se niegan escrituras y comandos.
    broken = plugin_fail_closed(
        driver, event_arg, ev_type, payload, plugin_failures,
        decision_sink=decision_log.make_sink(paths.state_root, compiled_dir if compiled_dir.is_dir() else None)
        if plugin_failures else None,
    )
    if broken is not None:
        code, resp, reason = broken
        print(f"[harness] blocked: {reason}", file=sys.stderr)
        print(json.dumps(resp, ensure_ascii=False))
        return code

    t0 = time.perf_counter()
    facts_dir = paths.memory_root / "facts"
    # U11: con el recuerdo automático apagado (`MEMORY_AUTO_RECALL`) ni se abre el almacén de fichas.
    mem_store = (
        MemoryStore(facts_dir)
        if MEMORY_AUTO_RECALL and ev_type is EventType.PRE_PROMPT and facts_dir.is_dir()
        else None
    )
    cp_store = (
        CheckpointStore(paths.state_root)
        if ev_type in (EventType.SESSION_START, EventType.STOP, EventType.SESSION_END)
        else None
    )
    board_brief, board_closure = _board_hooks(overlay.board if overlay else None, ev_type)
    # Con tablero, la foto y `cierres.jsonl` sustituyen al diario: dos resúmenes del mismo trabajo se contradicen.
    cont_store = (
        SessionContinuityStore(paths.state_root)
        if (overlay is None or overlay.board is None) and ev_type
        in (
            EventType.SESSION_START,
            EventType.PRE_PROMPT,
            EventType.POST_TOOL,
            EventType.STOP,
            EventType.SESSION_END,
        )
        else None
    )
    perms_path = compiled_dir / "permissions.json"
    code, resp = handle_runtime_event(
        driver.driver_id,
        ev_type,
        payload,
        reg,
        cache_dir=paths.outputs_cache_dir(),
        driver=driver,
        drivers_dir=d_dir,
        trust_tier=trust_tier,
        memory_store=mem_store,
        checkpoint_store=cp_store,
        compiled_permissions_path=perms_path if perms_path.is_file() else None,
        continuity_store=cont_store,
        tablero_brief=board_brief,
        cierre_registrar=board_closure,
        master_watch=_watch_hook(overlay.watch if overlay else None, ev_type, paths.state_root),
        turn_recorder=(
            (lambda pl: capture_turn(paths.state_root, pl))
            if ev_type is EventType.PRE_PROMPT
            else None
        ),
        session_reconciler=(
            (lambda pl: reconcile_session(paths.state_root, pl)) if ev_type is EventType.SESSION_START else None
        ),
        refs_watcher=(
            RefsWatcher(paths.state_root) if ev_type in (EventType.PRE_TOOL, EventType.POST_TOOL) else None
        ),
        matcher_shadow_path=paths.state_root / "shadow" / "matcher_wide.jsonl",
        decision_sink=(
            decision_log.make_sink(paths.state_root, compiled_dir if compiled_dir.is_dir() else None)
            if ev_type in (EventType.PRE_TOOL, EventType.POST_TOOL, EventType.PRE_PROMPT)
            else None
        ),
        veto_reminder=(
            VetoReminder(
                paths.state_root,
                owner_turns_path=owner_turns_path(paths.state_root),
                compiled_vetos_path=compiled_dir / "vetos.json",
                buzon_path=owner_vetos_path(),
                veto_fields=owner_veto_fields(),
                owner_store=owner,
            )
            if ev_type in (EventType.SESSION_START, EventType.PRE_PROMPT)
            else None
        ),
    )
    duration_ms = (time.perf_counter() - t0) * 1000.0

    decision = hook_response_decision(code, resp)
    saved_chars = int((resp.get("agency") or {}).get("saved_chars", 0))
    try:  # registrar nunca puede cambiar la decisión (un hook simultáneo negaba un Read por esto)
        TelemetryStore(paths.logs_dir()).record(
            GuardMetricEvent(
                guard_id=f"hook:{ev_type.value}",
                decision=decision,
                duration_ms=duration_ms,
                saved_chars=saved_chars,
                session_id=str(payload.get("session_id") or ""),
            )
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[harness] warning: telemetry not recorded ({type(exc).__name__}: {exc})"[:300], file=sys.stderr)

    emit_empty = bool(resolve_event_template(driver.response_template, event_arg, ev_type).get("emit_empty_on_allow", True))
    if resp or not emit_empty:
        print(json.dumps(resp, ensure_ascii=False))
    if code == 2:
        # Con rc=2 Claude Code solo lee stderr: sin esto el agente ve «No stderr output» (debate P2).
        print(_hook_reason(resp) or "blocked by the harness (no reason given)", file=sys.stderr)
    return code


def main(argv: list[str]) -> int:
    """Entrada del hook sin pasar por `harness.__main__`: acepta `hook <runtime> <evento> [opciones]`."""
    import argparse

    from harness.tools.events import TRUST_TIERS

    parser = argparse.ArgumentParser(prog="harness")
    sub = parser.add_subparsers(dest="command", required=True)
    hook_p = sub.add_parser("hook", help="Run the hook bridge through stdin/stdout")
    hook_p.add_argument("runtime", help="Name or alias of the driver in adapters/drivers/*.json")
    hook_p.add_argument("event", help="Event, canonical or native to the driver")
    hook_p.add_argument("--trust-tier", choices=TRUST_TIERS, default="trusted_local")
    hook_p.add_argument("--drivers-dir", default=None)
    args = parser.parse_args(argv)
    return _cmd_hook_safe(
        args.runtime,
        args.event,
        trust_tier=args.trust_tier,
        drivers_dir=Path(args.drivers_dir) if args.drivers_dir else None,
    )
