"""credentials_guard: los .env con nombre, y una carpeta de secretos que añade una capa (auditoría del 2 dic)."""

from __future__ import annotations

import pytest

from harness.governance.guards import DecisionKind, make_credentials_guard
from harness.tools.events import EventType, HarnessEvent


# Como la declara una capa en `[[protected_files]]`; sin ella, el núcleo no sabe de esa carpeta.
credentials_guard = make_credentials_guard([("secrets store", r"(?i)my-vault[/\\]+secrets(?![\w.-])")])


def _bash(cmd: str) -> DecisionKind:
    return credentials_guard(
        HarnessEvent(EventType.PRE_TOOL, "claude-code", tool_name="Bash", tool_input={"command": cmd})
    ).decision


def _read(path: str) -> DecisionKind:
    return credentials_guard(
        HarnessEvent(EventType.PRE_TOOL, "claude-code", tool_name="Read", tool_input={"file_path": path})
    ).decision


@pytest.mark.parametrize(
    "cmd",
    [
        "cat C:/Users/you/my-vault/secrets/api.env",
        r"type C:\Users\you\my-vault\secrets\x.txt",
        "cat my-vault/secrets/notas.txt",
        "ls ~/my-vault/secrets",
        "cat ~/proj/prod.env",
        "head -3 'config/api.env'",
        "cat ~/proj/prod.env.local",
        "type api.env.bak",
        "git commit -F .env",
        "git commit --file=config/prod.env",
        "git add .env",
        "git -C repo add my-vault/secrets/x.txt",
    ],
)
def test_access_to_secrets_store_or_named_env_is_denied(cmd):
    assert _bash(cmd) is DecisionKind.DENY


@pytest.mark.parametrize(
    "path",
    [r"C:\Users\you\my-vault\secrets\api.env", "C:/Users/you/proj/prod.env"],
)
def test_read_tool_on_secrets_is_denied(path):
    assert _read(path) is DecisionKind.DENY


@pytest.mark.parametrize(
    "cmd",
    [
        'grep -rn "process.env.API_URL" src',
        "grep -rn import.meta.env src",
        "cat config/prod.env.example",
        "cat harness/governance/secrets_scan.py",
        "cat environment.yml",
        "ls my-vault/secrets_policy.md",
        "cat x.env.sample",
        "py -c 'self.env.get(1)'",
    ],
)
def test_lookalikes_are_allowed(cmd):
    assert _bash(cmd) is DecisionKind.ALLOW
