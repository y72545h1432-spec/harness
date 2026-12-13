"""Auditoría del 2 dic: `doctor --fix` borraba locks vivos y `deploy` veía deriva en un fin de línea."""

from __future__ import annotations

import time
from pathlib import Path

from harness.lifecycle.multisession import MultisesionStore
from harness.tools.deploy import AdapterTarget, check_sync
from tests.test_observability_doctor_fix import _clone_full_repo


def test_fix_keeps_a_lock_with_recent_heartbeat_and_purges_a_dead_one(tmp_path: Path, seed_mirror) -> None:
    from harness.observability.doctor import fix_doctor

    paths = _clone_full_repo(tmp_path)
    seed_mirror(paths.code_root, paths.data_root)
    ms = MultisesionStore(paths.state_root)
    now = time.time()
    ms.acquire_lock("vivo", "s-vivo", scope="global", ttl_seconds=1000.0, now=now - 2000.0)
    ms.heartbeat_lock("vivo", "s-vivo", scope="global", now=now - 10.0)
    ms.acquire_lock("muerto", "s-muerto", scope="global", ttl_seconds=5.0, now=100.0)

    fix_doctor(paths)
    names = sorted(p.stem for p in (paths.state_root / "multisession" / "locks").glob("*.json"))
    assert any("vivo" in n for n in names), names
    assert not any("muerto" in n for n in names), names


def test_line_endings_alone_are_not_drift_but_content_is(tmp_path: Path) -> None:
    src, dst = tmp_path / "src.md", tmp_path / "dst.md"
    src.write_bytes(b"uno\r\ndos\r\n")
    dst.write_bytes(b"uno\ndos\n")
    assert check_sync([AdapterTarget("x", src, dst)])[0].state == "in_sync"
    dst.write_bytes(b"uno\ntres\n")
    assert check_sync([AdapterTarget("x", src, dst)])[0].state == "drifted"
