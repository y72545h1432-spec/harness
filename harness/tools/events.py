"""Contrato único de eventos multi-runtime gobernado por drivers declarativos."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

TRUST_TIERS: tuple[str, ...] = ("trusted_local", "sandboxed", "untrusted_external")


class EventType(str, Enum):
    SESSION_START = "SessionStart"
    PRE_PROMPT = "PrePrompt"
    PRE_TOOL = "PreTool"
    POST_TOOL = "PostTool"
    PRE_COMPACT = "PreCompact"
    STOP = "Stop"
    SESSION_END = "SessionEnd"


class RuntimeKind(str, Enum):
    CLAUDE_CODE = "claude-code"
    ANTIGRAVITY = "antigravity"


class DecisionKind(str, Enum):
    ALLOW = "allow"
    WARN = "warn"
    # Pide confirmación a la persona. Nunca vale como `allow`: un runtime sin `ask` lo recibe como `deny` (bridge).
    ASK = "ask"
    DENY = "deny"


@dataclass(frozen=True)
class HarnessEvent:
    """Evento normalizado independiente del runtime origen."""

    event_type: EventType
    runtime: RuntimeKind | str
    cwd: str = ""
    tool_name: str = ""
    tool_input: dict[str, Any] = field(default_factory=dict)
    prompt: str = ""
    session_id: str = ""
    raw: dict[str, Any] = field(default_factory=dict)
    trust_tier: str = "trusted_local"
    raw_tool_name: str = ""
    tool_mapped: bool = True
    tool_in_ui_allowlist: bool = False
    unmapped_policy: str = ""


@dataclass(frozen=True)
class GuardDecision:
    """Resultado de evaluar una guarda sobre un `HarnessEvent`."""

    guard_id: str
    decision: DecisionKind
    reason: str = ""
    duration_ms: float = 0.0


@dataclass(frozen=True)
class DriverSpec:
    """Especificación declarativa de un agente externo (`adapters/drivers/*.json`)."""

    driver_id: str
    aliases: tuple[str, ...] = ()
    event_map: dict[str, str] = field(default_factory=dict)
    extractors: dict[str, str] = field(default_factory=dict)
    tool_map: dict[str, dict[str, Any]] = field(default_factory=dict)
    response_template: dict[str, Any] = field(default_factory=dict)
    instruction_targets: tuple[dict[str, str], ...] = ()
    ui_allowlist: tuple[str, ...] = ()
    unmapped_policy: str = ""
    # Sitios del home que el runtime carga solo como instrucciones, además de lo desplegado: `carpeta/` (todo lo que
    # tenga dentro) o un fichero; `*` es una carpeta cualquiera. `prefix_door_guard` impide que el agente los escriba.
    autoload_rel_home: tuple[str, ...] = ()
    install_marker: str = ""  # ruta relativa al home que solo existe si el runtime está instalado; "" = sin señal
    unwrap_json_string_args: bool = False
    prompt_wrapper_tag: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> DriverSpec:
        return cls(
            driver_id=str(raw["driver_id"]),
            aliases=tuple(str(a) for a in (raw.get("aliases") or ())),
            event_map=dict(raw.get("event_map") or {}),
            extractors=dict(raw.get("extractors") or {}),
            tool_map=dict(raw.get("tool_map") or {}),
            response_template=dict(raw.get("response_template") or {}),
            instruction_targets=tuple(dict(t) for t in (raw.get("instruction_targets") or ())),
            ui_allowlist=tuple(str(t) for t in (raw.get("ui_allowlist") or ())),
            unmapped_policy=str(raw.get("unmapped_policy") or ""),
            autoload_rel_home=tuple(str(t) for t in (raw.get("autoload_rel_home") or ())),
            install_marker=str(raw.get("install_marker") or ""),
            unwrap_json_string_args=bool(raw.get("unwrap_json_string_args", False)),
            prompt_wrapper_tag=str(raw.get("prompt_wrapper_tag") or ""),
        )


def _lookup_dotted(payload: Any, path_expr: str) -> Any:
    for branch in path_expr.split("|"):
        expr = branch.strip()
        if not expr:
            continue
        cur = payload
        ok = True
        for part in expr.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
                cur = cur[int(part)]
            else:
                ok = False
                break
        if ok and cur not in (None, ""):
            return cur
    return None


def load_driver_specs(drivers_dir: Path) -> dict[str, DriverSpec]:
    """Carga todos los drivers `*.json` indexados por `driver_id`."""
    d_dir = Path(drivers_dir)
    if not d_dir.is_dir():
        return {}
    specs: dict[str, DriverSpec] = {}
    for jf in sorted(d_dir.glob("*.json")):
        raw = json.loads(jf.read_text(encoding="utf-8"))
        spec = DriverSpec.from_dict(raw)
        specs[spec.driver_id] = spec
    return specs


def resolve_driver(name_or_runtime: str | RuntimeKind, drivers_dir: Path) -> DriverSpec | None:
    """Resuelve un `DriverSpec` por `driver_id` o cualquiera de sus `aliases`."""
    key = name_or_runtime.value if isinstance(name_or_runtime, RuntimeKind) else str(name_or_runtime)
    needle = key.strip().lower()
    specs = load_driver_specs(drivers_dir)
    for spec in specs.values():
        if spec.driver_id.lower() == needle or any(a.lower() == needle for a in spec.aliases):
            return spec
    return None


def resolve_event_type(driver: DriverSpec | None, raw_event: str) -> EventType:
    """Convierte nombre nativo o canónico de evento a `EventType`."""
    if driver is not None and raw_event in driver.event_map:
        return EventType(driver.event_map[raw_event])
    return EventType(raw_event)


def extract_tool_output(driver: DriverSpec | None, payload: dict[str, Any]) -> str:
    """Extrae la salida de herramienta según `driver.extractors['tool_output']`."""
    expr = (driver.extractors.get("tool_output") if driver is not None else None) or "tool_output|tool_response|toolResponse"
    val = _lookup_dotted(payload, expr)
    if val is None:
        return ""
    if isinstance(val, str):
        return val
    # Claude Code sends a shell result as {"stdout", "stderr", ...}. json.dumps would turn its newlines into the text
    # `\n`, and a count at the start of a line ("\n40 passed") would no longer match `\b\d+\s+passed`.
    if isinstance(val, dict) and (isinstance(val.get("stdout"), str) or isinstance(val.get("stderr"), str)):
        parts = [val.get(k) for k in ("stdout", "stderr")]
        return "\n".join(p for p in parts if isinstance(p, str) and p)
    return json.dumps(val, ensure_ascii=False)


def _parse_args_dict(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return dict(raw_args)
    if isinstance(raw_args, str):
        text = raw_args.strip()
        if text.startswith("{"):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    return dict(parsed)
            except ValueError:
                pass
    return {}


def _unwrap_str(value: Any, *, enabled: bool) -> str:
    text = str(value or "")
    if not enabled:
        return text
    stripped = text.strip()
    if len(stripped) >= 2 and stripped[0] == '"' and stripped[-1] == '"':
        try:
            decoded = json.loads(stripped)
            if isinstance(decoded, str):
                return decoded
        except ValueError:
            pass
    return text


def _unwrap_prompt_tag(prompt: str, tag: str) -> str:
    if not prompt or not tag:
        return prompt
    esc = re.escape(tag)
    m = re.search(rf"<{esc}>\s*(.*?)\s*</{esc}>", prompt, re.S)
    return m.group(1).strip() if m else prompt


def _map_edit_file_args(args_dict: dict[str, Any], *, unwrap: bool) -> dict[str, str]:
    file_path = _unwrap_str(args_dict.get("Path"), enabled=unwrap)
    old_parts: list[str] = []
    new_parts: list[str] = []
    target = _unwrap_str(args_dict.get("Target"), enabled=unwrap)
    replacement = _unwrap_str(args_dict.get("Replacement"), enabled=unwrap)
    if target:
        old_parts.append(target)
    if replacement:
        new_parts.append(replacement)
    edits = args_dict.get("Edits")
    if isinstance(edits, list):
        for item in edits:
            if not isinstance(item, dict):
                continue
            t = _unwrap_str(item.get("Target"), enabled=unwrap)
            r = _unwrap_str(item.get("Replacement"), enabled=unwrap)
            if t:
                old_parts.append(t)
            if r:
                new_parts.append(r)
    return {
        "file_path": file_path,
        "old_string": "\n".join(old_parts),
        "new_string": "\n".join(new_parts),
    }


def normalize_event(
    driver: DriverSpec,
    event_type: EventType,
    payload: dict[str, Any],
    *,
    trust_tier: str = "untrusted_external",
) -> HarnessEvent:
    """Normaliza un payload usando `DriverSpec`; `trust_tier` nunca se lee del `payload`."""
    safe_tier = trust_tier if trust_tier in TRUST_TIERS else "untrusted_external"
    ext = driver.extractors
    unwrap = driver.unwrap_json_string_args
    cwd = str(_lookup_dotted(payload, ext.get("cwd", "cwd")) or "")
    prompt = _unwrap_prompt_tag(
        str(_lookup_dotted(payload, ext.get("prompt", "prompt")) or ""),
        driver.prompt_wrapper_tag,
    )
    session_id = str(_lookup_dotted(payload, ext.get("session_id", "session_id")) or "")
    raw_tool_name = str(_lookup_dotted(payload, ext.get("tool_name", "tool_name")) or "")
    raw_args = _lookup_dotted(payload, ext.get("tool_input", "tool_input"))
    args_dict = _parse_args_dict(raw_args)

    rule = driver.tool_map.get(raw_tool_name)
    tool_mapped = isinstance(rule, dict)
    in_ui_allowlist = raw_tool_name in driver.ui_allowlist
    if isinstance(rule, dict):
        mode = str(rule.get("mode") or "")
        if mode == "mcp_call":
            srv_key = str(rule.get("server_key") or "ServerName")
            tool_key = str(rule.get("tool_key") or "ToolName")
            args_key = str(rule.get("args_key") or "Arguments")
            srv = _unwrap_str(args_dict.get(srv_key), enabled=unwrap).strip()
            tname = _unwrap_str(args_dict.get(tool_key), enabled=unwrap).strip()
            mapped_name = f"mcp__{srv}__{tname}" if (srv or tname) else raw_tool_name
            mapped_input = _parse_args_dict(args_dict.get(args_key))
        elif mode == "edit_file":
            mapped_name = "Edit"
            mapped_input = _map_edit_file_args(args_dict, unwrap=unwrap)
        elif mode == "manage_task":
            action = _unwrap_str(args_dict.get("Action"), enabled=unwrap).strip().lower()
            if action == "send_input":
                mapped_name = "PowerShell"
                mapped_input = {"command": _unwrap_str(args_dict.get("Input"), enabled=unwrap)}
            else:
                mapped_name = raw_tool_name
                mapped_input = args_dict
                in_ui_allowlist = True
        elif mode == "run_workflow":
            mapped_name = "run_workflow"
            mapped_input = {
                "script": _unwrap_str(args_dict.get("Script"), enabled=unwrap),
                "file_path": _unwrap_str(args_dict.get("ScriptPath"), enabled=unwrap),
                "cwd": _unwrap_str(args_dict.get("Cwd"), enabled=unwrap),
            }
        else:
            mapped_name = str(rule.get("target") or raw_tool_name)
            arg_spec = rule.get("args") or {}
            if arg_spec:
                mapped_input = {
                    str(dst_key): _unwrap_str(args_dict.get(str(src_key)), enabled=unwrap)
                    for dst_key, src_key in arg_spec.items()
                }
            else:
                mapped_input = args_dict
    else:
        mapped_name = raw_tool_name
        mapped_input = args_dict

    runtime_val: RuntimeKind | str
    try:
        runtime_val = RuntimeKind(driver.driver_id)
    except ValueError:
        runtime_val = driver.driver_id

    return HarnessEvent(
        event_type=event_type,
        runtime=runtime_val,
        cwd=cwd,
        tool_name=mapped_name,
        tool_input=mapped_input,
        prompt=prompt,
        session_id=session_id,
        raw=dict(payload),
        trust_tier=safe_tier,
        raw_tool_name=raw_tool_name,
        tool_mapped=tool_mapped,
        tool_in_ui_allowlist=in_ui_allowlist,
        unmapped_policy=driver.unmapped_policy,
    )


def from_claude_payload(
    event_type: EventType,
    payload: dict[str, Any],
    *,
    trust_tier: str = "trusted_local",
) -> HarnessEvent:
    """Normaliza un payload de hook de Claude Code."""
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = {}
    safe_tier = trust_tier if trust_tier in TRUST_TIERS else "untrusted_external"
    return HarnessEvent(
        event_type=event_type,
        runtime=RuntimeKind.CLAUDE_CODE,
        cwd=str(payload.get("cwd") or ""),
        tool_name=str(payload.get("tool_name") or ""),
        tool_input=dict(tool_input),
        prompt=str(payload.get("prompt") or ""),
        session_id=str(payload.get("session_id") or ""),
        raw=dict(payload),
        trust_tier=safe_tier,
    )


def _map_antigravity_tool(tool_name: str, args: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if tool_name == "run_command":
        return "PowerShell", {"command": _unwrap_str(args.get("CommandLine"), enabled=True)}
    if tool_name == "read_file":
        return "Read", {"file_path": _unwrap_str(args.get("Path"), enabled=True)}
    if tool_name == "read_resource":
        return "Read", {"file_path": _unwrap_str(args.get("Uri"), enabled=True)}
    if tool_name == "search_web":
        return "WebSearch", {
            "query": _unwrap_str(args.get("query"), enabled=True),
            "domain": _unwrap_str(args.get("domain"), enabled=True),
        }
    if tool_name == "write_file":
        return "Write", {
            "file_path": _unwrap_str(args.get("Path"), enabled=True),
            "content": _unwrap_str(args.get("Content"), enabled=True),
        }
    if tool_name == "edit_file":
        return "Edit", _map_edit_file_args(args, unwrap=True)
    if tool_name == "call_mcp_tool":
        srv = _unwrap_str(args.get("ServerName"), enabled=True).strip()
        tname = _unwrap_str(args.get("ToolName"), enabled=True).strip()
        return (f"mcp__{srv}__{tname}" if (srv or tname) else tool_name), _parse_args_dict(args.get("Arguments"))
    if tool_name == "manage_task":
        if _unwrap_str(args.get("Action"), enabled=True).strip().lower() == "send_input":
            return "PowerShell", {"command": _unwrap_str(args.get("Input"), enabled=True)}
        return tool_name, dict(args)
    if tool_name == "run_workflow":
        return "run_workflow", {
            "script": _unwrap_str(args.get("Script"), enabled=True),
            "file_path": _unwrap_str(args.get("ScriptPath"), enabled=True),
            "cwd": _unwrap_str(args.get("Cwd"), enabled=True),
        }
    return tool_name, dict(args)


def from_antigravity_payload(
    event_type: EventType,
    payload: dict[str, Any],
    *,
    trust_tier: str = "trusted_local",
) -> HarnessEvent:
    """Normaliza un payload de hook de Antigravity al contrato común."""
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        tool_call = {}
    raw_tool_name = str(tool_call.get("name") or payload.get("tool_name") or "")
    raw_args = _parse_args_dict(tool_call.get("args"))
    mapped_name, mapped_input = _map_antigravity_tool(raw_tool_name, raw_args)

    cwd = str(payload.get("cwd") or "")
    if not cwd:
        workspace_paths = payload.get("workspacePaths")
        if isinstance(workspace_paths, list) and workspace_paths:
            cwd = str(workspace_paths[0] or "")

    safe_tier = trust_tier if trust_tier in TRUST_TIERS else "untrusted_external"
    raw_prompt = str(payload.get("prompt") or payload.get("userPrompt") or payload.get("lastUserInput") or "")
    return HarnessEvent(
        event_type=event_type,
        runtime=RuntimeKind.ANTIGRAVITY,
        cwd=cwd,
        tool_name=mapped_name,
        tool_input=mapped_input,
        prompt=_unwrap_prompt_tag(raw_prompt, "USER_REQUEST"),
        session_id=str(payload.get("conversationId") or payload.get("session_id") or ""),
        raw=dict(payload),
        trust_tier=safe_tier,
    )
