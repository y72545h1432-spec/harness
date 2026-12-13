"""Pruebas de leases TTL con PID vivo y handoff en SessionStart/Stop."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from harness.execution.checkpoint import CheckpointStore
from harness.governance.bridge import handle_runtime_event
from harness.governance.registry import GuardRegistry
from harness.lifecycle import MultisesionStore
from harness.tools.events import EventType


def test_multisession_heartbeat_orphan_pid_and_purge(tmp_path: Path) -> None:
    ms = MultisesionStore(tmp_path / "state")
    ok1, info1 = ms.acquire_lock("gpu", "sess-a", scope="global", ttl_seconds=30.0, now=100.0)
    assert ok1 is True and info1.last_heartbeat == 100.0

    refreshed = ms.heartbeat_lock("gpu", "sess-a", scope="global", now=125.0)
    assert refreshed is not None and refreshed.last_heartbeat == 125.0

    # Aún dentro del TTL extendido por heartbeat (140 - 125 = 15 <= 30)
    ok2, _ = ms.acquire_lock("gpu", "sess-b", scope="global", ttl_seconds=30.0, now=140.0)
    assert ok2 is False

    # Si el PID murió, se permite tomar el lock huérfano inmediatamente
    ok3, info3 = ms.acquire_lock(
        "gpu",
        "sess-b",
        scope="global",
        ttl_seconds=30.0,
        now=141.0,
        is_pid_alive=lambda _pid: False,
    )
    assert ok3 is True and info3.owner_session == "sess-b"

    # Otro lock expirado se purga sin borrar locks vivos
    ms.acquire_lock("temp", "sess-c", scope="project", ttl_seconds=10.0, now=141.0)
    purged = ms.purge_expired_locks(now=160.0, is_pid_alive=lambda _pid: True)
    assert "project:temp" in purged
    assert "global:gpu" not in purged


def test_bridge_saves_handoff_on_stop_and_injects_on_session_start(tmp_path: Path) -> None:
    proj = tmp_path / "demo_repo"
    proj.mkdir()
    cp_store = CheckpointStore(tmp_path / "state")
    reg = GuardRegistry()

    code_stop, _ = handle_runtime_event(
        "claude-code",
        EventType.STOP,
        {
            "cwd": str(proj),
            "session_id": "s1",
            "handoff": {
                "summary": "Parser SRT listo y medido.",
                "next_step": "Correr benchmark A/B",
                "pending_tasks": ["run-ab"],
            },
        },
        reg,
        checkpoint_store=cp_store,
    )
    assert code_stop == 0

    code_start, resp_start = handle_runtime_event(
        "claude-code",
        EventType.SESSION_START,
        {"cwd": str(proj)},
        reg,
        checkpoint_store=cp_store,
    )
    assert code_start == 0
    ctx = resp_start.get("hookSpecificOutput", {}).get("additionalContext", "")
    assert "[handoff" in ctx
    assert "Parser SRT listo y medido." in ctx
    assert "Correr benchmark A/B" in ctx


def test_un_lock_de_un_proceso_que_no_se_deja_mirar_cuenta_como_vivo(tmp_path: Path) -> None:
    """Otro usuario o el sistema: mirarlo da «acceso denegado», que no es «no existe». PID 4 (System) en Windows y 1
    (init) en POSIX están siempre vivos, y solo un administrador los puede abrir."""
    ms = MultisesionStore(tmp_path / "state")
    foreign = 4 if os.name == "nt" else 1
    # En Windows un proceso muerto sigue existiendo mientras alguien guarde su handle (`dead`); sin él, ya no hay tal PID.
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    gone_pid = gone.pid
    del gone
    for resource, pid in (("ajeno", foreign), ("borrado", gone_pid), ("muerto", dead.pid), ("propio", os.getpid())):
        assert ms.acquire_lock(resource, "s1", ttl_seconds=1000, now=100.0)[0]
        [path] = [f for f in (tmp_path / "state").rglob("*.json") if resource in f.name]
        data = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**data, "pid": pid}), encoding="utf-8")
    assert ms.acquire_lock("ajeno", "s2", now=101.0)[0] is False
    purged = ms.purge_expired_locks(now=101.0)
    assert purged == ["project:borrado", "project:muerto"]
