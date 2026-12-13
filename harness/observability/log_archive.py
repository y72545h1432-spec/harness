"""Archivo comprimido de los registros del arnés (Ola 4.3, T7; regla `observability.record_everything`).

Nada se borra por viejo: cuando un registro vivo pasa de `max_bytes`, se renombra (atómico; los hooks abren el
fichero por ruta en cada escritura y siguen en uno nuevo), se comprime a
`<archive_dir>/<nombre>/<sello>.jsonl.gz`, se relee la copia comprimida y solo si trae las mismas líneas byte a byte
se quita el crudo renombrado. Un corte a mitad deja el `.rotating` y la siguiente corrida lo termina.
"""

from __future__ import annotations

import gzip
import hashlib
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

LOG_NAMES = ("guard_decisions.jsonl", "events.jsonl", "aux_hooks.jsonl", "statusline.jsonl",
             "hook_entry_failures.jsonl", "matcher_shadow.jsonl")
DEFAULT_MAX_BYTES = 64 * 1024 * 1024
ROTATING = ".rotating.jsonl"


@dataclass(frozen=True)
class ArchiveResult:
    name: str
    action: str  # archived | skipped | locked | error
    detail: str = ""


def _digest(path: Path, opener=open) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    with opener(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
            n += chunk.count(b"\n")
    return h.hexdigest(), n


def _compress(rotated: Path, archive_dir: Path, stem: str) -> ArchiveResult:
    stamp = rotated.name[len(stem) + 1:-len(ROTATING)]
    dest = archive_dir / stem / f"{stamp}.jsonl.gz"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    with open(rotated, "rb") as src, gzip.open(tmp, "wb", compresslevel=6) as gz:
        for chunk in iter(lambda: src.read(1 << 20), b""):
            gz.write(chunk)
    raw_sha, raw_lines = _digest(rotated)
    gz_sha, _ = _digest(tmp, gzip.open)
    if raw_sha != gz_sha:
        tmp.unlink(missing_ok=True)
        return ArchiveResult(stem, "error", f"the compressed copy does not match; the raw log stays in {rotated}")
    os.replace(tmp, dest)
    rotated.unlink()
    return ArchiveResult(stem, "archived", f"{raw_lines} lines -> {dest} ({dest.stat().st_size} B)")


def archive_logs(logs_dir: Path, archive_dir: Path, *, max_bytes: int = DEFAULT_MAX_BYTES,
                 names: tuple[str, ...] = LOG_NAMES, now: datetime | None = None) -> list[ArchiveResult]:
    logs_dir, archive_dir = Path(logs_dir), Path(archive_dir)
    out: list[ArchiveResult] = []
    for name in names:
        stem = name[: -len(".jsonl")]
        for left in sorted(logs_dir.glob(f"{stem}.*{ROTATING}")):  # corrida anterior cortada a mitad
            out.append(_compress(left, archive_dir, stem))
        live = logs_dir / name
        if not live.is_file() or live.stat().st_size < max_bytes:
            out.append(ArchiveResult(stem, "skipped"))
            continue
        stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%S%fZ")
        rotated = logs_dir / f"{stem}.{stamp}{ROTATING}"
        for attempt in range(10):
            try:
                os.replace(live, rotated)
                break
            except PermissionError:  # un hook lo tiene abierto ahora mismo
                time.sleep(0.2)
        else:
            out.append(ArchiveResult(stem, "locked", "another process has it open; the next run tries again"))
            continue
        try:
            out.append(_compress(rotated, archive_dir, stem))
        except OSError as exc:
            out.append(ArchiveResult(stem, "error", f"{exc}; the raw log stays in {rotated}"))
    return out
