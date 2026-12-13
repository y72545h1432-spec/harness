"""Motor de eficiencia de contexto inspirado en Agency (arXiv:2611.12122)."""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


@dataclass(frozen=True)
class CompactedOutput:
    """Resultado de compactar una salida pesada de herramienta."""

    text: str
    compacted: bool
    original_chars: int
    returned_chars: int
    saved_chars: int
    total_lines: int
    artifact_path: Path | None


def _sanitize_label(label: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", label.strip())
    return cleaned or "tool"


def compact_tool_output(
    text: str,
    cache_dir: Path,
    label: str = "tool",
    max_chars: int = 2400,
    head_lines: int = 20,
    tail_lines: int = 15,
) -> CompactedOutput:
    """Si la salida excede `max_chars`, guarda el crudo en disco y devuelve vista compacta."""
    lines = text.splitlines()
    total_lines = len(lines)
    orig_len = len(text)

    if orig_len <= max_chars:
        return CompactedOutput(
            text=text,
            compacted=False,
            original_chars=orig_len,
            returned_chars=orig_len,
            saved_chars=0,
            total_lines=total_lines,
            artifact_path=None,
        )

    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    safe_label = _sanitize_label(label)
    cache_dir.mkdir(parents=True, exist_ok=True)
    artifact_path = cache_dir / f"{safe_label}_{digest}.txt"
    artifact_path.write_text(text, encoding="utf-8")

    if total_lines > head_lines + tail_lines:
        head = "\n".join(lines[:head_lines])
        tail = "\n".join(lines[-tail_lines:]) if tail_lines > 0 else ""
        omitted_lines = total_lines - head_lines - tail_lines
        omitted_chars = max(0, orig_len - len(head) - len(tail))
        marker = (
            f"\n... [compacted: {omitted_lines} lines / {omitted_chars} chars left out of {total_lines} lines in total; "
            f"full output in {artifact_path}] ...\n"
        )
        compact_text = f"{head}{marker}{tail}"
    else:
        keep_head = max(200, max_chars // 2)
        keep_tail = max(200, max_chars // 4)
        head = text[:keep_head]
        tail = text[-keep_tail:]
        omitted_chars = max(0, orig_len - len(head) - len(tail))
        marker = (
            f"\n... [compacted: {omitted_chars} chars left out of {orig_len} in total ({total_lines} lines); full output "
            f"in {artifact_path}] ...\n"
        )
        compact_text = f"{head}{marker}{tail}"

    returned_len = len(compact_text)
    return CompactedOutput(
        text=compact_text,
        compacted=True,
        original_chars=orig_len,
        returned_chars=returned_len,
        saved_chars=max(0, orig_len - returned_len),
        total_lines=total_lines,
        artifact_path=artifact_path,
    )


def prune_outputs_cache(cache_dir: Path, *, max_age_days: float = 7.0, max_files: int = 500) -> int:
    """Retención de `cache/outputs`: borra los `.txt` con más de `max_age_days` y, de lo que quede, los más viejos
    que pasen de `max_files`. Devuelve cuántos borró. Nunca lanza: una retención rota no tumba el hook."""
    removed = 0
    try:
        entries: list[tuple[float, Path]] = []
        for p in Path(cache_dir).glob("*.txt"):
            try:
                entries.append((p.stat().st_mtime, p))
            except OSError:
                continue
        cutoff = time.time() - max_age_days * 86400.0
        keep: list[tuple[float, Path]] = []
        for mtime, p in entries:
            if mtime < cutoff:
                try:
                    p.unlink()
                    removed += 1
                except OSError:
                    keep.append((mtime, p))
            else:
                keep.append((mtime, p))
        keep.sort(key=lambda e: (e[0], e[1].name))
        for _, p in keep[: max(0, len(keep) - max_files)]:
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
    except OSError:
        pass
    return removed


@dataclass(frozen=True)
class ContextItem:
    """Elemento de contexto evaluable para garbage collection."""

    id: str
    text: str
    pinned: bool = False


@dataclass(frozen=True)
class PruneReport:
    """Resultado de podar elementos de contexto dentro de un presupuesto."""

    kept: tuple[ContextItem, ...]
    dropped_ids: tuple[str, ...]
    saved_chars: int


def prune_context_items(items: Sequence[ContextItem], max_total_chars: int) -> PruneReport:
    """Mantiene siempre los ítems `pinned` y los no-pinned más recientes dentro del tope."""
    pinned_chars = sum(len(it.text) for it in items if it.pinned)
    remaining = max(0, max_total_chars - pinned_chars)

    kept_indices: set[int] = {idx for idx, it in enumerate(items) if it.pinned}
    for idx in range(len(items) - 1, -1, -1):
        it = items[idx]
        if it.pinned:
            continue
        item_len = len(it.text)
        if item_len <= remaining:
            kept_indices.add(idx)
            remaining -= item_len

    kept = tuple(it for idx, it in enumerate(items) if idx in kept_indices)
    dropped = tuple(it for idx, it in enumerate(items) if idx not in kept_indices)
    return PruneReport(
        kept=kept,
        dropped_ids=tuple(it.id for it in dropped),
        saved_chars=sum(len(it.text) for it in dropped),
    )
