"""Servidor MCP estándar JSON-RPC 2.0 sobre stdio (estrictamente solo lectura)."""

from __future__ import annotations

import json
import time
from typing import Any, Callable, TextIO

READONLY_TOOL_SCHEMAS: tuple[dict[str, Any], ...] = (
    {
        "name": "harness_policy_status",
        "description": "State of the compiled policy: its checks and how many decisions it has.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "harness_memory_search",
        "description": "Search the durable facts in harness-memory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["query"],
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "harness_skills_search",
        "description": "Search the installed skills without loading them all.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["query"],
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "harness_doctor",
        "description": "Run the structural checks of `harness doctor`.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "harness_handoff_read",
        "description": "Read the last handoff, or search the log that sessions and agents share.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string"},
                "branch": {"type": "string"},
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            },
        },
        "annotations": {"readOnlyHint": True},
    },
)


def _rpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle_mcp_request(
    req: dict[str, Any],
    providers: dict[str, Callable[[dict[str, Any]], Any]],
    *,
    on_call: Callable[[str, float, bool], None] | None = None,
) -> dict[str, Any] | None:
    """Procesa un mensaje JSON-RPC 2.0 MCP; devuelve None para notificaciones."""
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params")

    if method == "notifications/initialized" and req_id is None:
        return None
    if not isinstance(method, str):
        return _rpc_error(req_id, -32600, "Invalid JSON-RPC request: 'method' is missing")

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "harness-v2", "version": "0.1.0"},
            },
        }

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": list(READONLY_TOOL_SCHEMAS)},
        }

    if method == "tools/call":
        if not isinstance(params, dict):
            return _rpc_error(req_id, -32602, "Invalid parameters in tools/call")
        tool_name = str(params.get("name") or "")
        args = params.get("arguments")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return _rpc_error(req_id, -32602, "'arguments' must be a JSON object")
        handler = providers.get(tool_name)
        if handler is None:
            return _rpc_error(req_id, -32602, f"Unknown tool, or not allowed: {tool_name}")

        t0 = time.perf_counter()
        try:
            payload = handler(args)
            ok = True
            result = {
                "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                "isError": False,
            }
        except Exception as exc:  # noqa: BLE001
            ok = False
            result = {
                "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}],
                "isError": True,
            }
        elapsed = (time.perf_counter() - t0) * 1000.0
        if on_call is not None:
            on_call(tool_name, elapsed, ok)
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    return _rpc_error(req_id, -32601, f"Method not supported (this server is read-only): {method}")


def serve_mcp_stdio(
    stdin: TextIO,
    stdout: TextIO,
    providers: dict[str, Callable[[dict[str, Any]], Any]],
    *,
    on_call: Callable[[str, float, bool], None] | None = None,
) -> None:
    """Bucle síncrono de línea JSON-RPC sobre stdio."""
    for raw_line in stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = _rpc_error(None, -32700, f"Invalid JSON: {exc}")
        else:
            if not isinstance(req, dict):
                resp = _rpc_error(None, -32600, "the message must be a JSON object")
            else:
                resp = handle_mcp_request(req, providers, on_call=on_call)
        if resp is not None:
            stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            stdout.flush()
