from __future__ import annotations

import io
import json

from harness.tools.mcp_server import READONLY_TOOL_SCHEMAS, handle_mcp_request, serve_mcp_stdio


def test_mcp_stdio_cycle_readonly_and_unknown_method() -> None:
    calls: list[tuple[str, bool]] = []
    providers = {
        "harness_policy_status": lambda _args: {"ok": True, "active": 30},
        "harness_memory_search": lambda args: {"query": args["query"], "results": []},
        "harness_skills_search": lambda args: {"query": args["query"], "skills": []},
        "harness_doctor": lambda _args: {"ok": True, "checks": []},
        "harness_handoff_read": lambda args: {"found": False, "project": args.get("project")},
    }
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "harness_policy_status", "arguments": {}},
        },
        {"jsonrpc": "2.0", "id": 4, "method": "tools/write_something"},
    ]
    stdin = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
    stdout = io.StringIO()
    serve_mcp_stdio(stdin, stdout, providers, on_call=lambda name, _ms, ok: calls.append((name, ok)))

    responses = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
    assert len(responses) == 4  # notificación no emite respuesta
    assert responses[0]["id"] == 1 and responses[0]["result"]["serverInfo"]["name"] == "harness-v2"
    tools = responses[1]["result"]["tools"]
    assert len(tools) == 5
    assert all(t["annotations"]["readOnlyHint"] is True for t in tools)
    payload = json.loads(responses[2]["result"]["content"][0]["text"])
    assert payload == {"ok": True, "active": 30}
    assert responses[3]["error"]["code"] == -32601
    assert calls == [("harness_policy_status", True)]


def test_mcp_rejects_nonexistent_tool() -> None:
    resp = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "delete_everything"}},
        {s["name"]: (lambda _a: {}) for s in READONLY_TOOL_SCHEMAS},
    )
    assert resp is not None and resp["error"]["code"] == -32602
