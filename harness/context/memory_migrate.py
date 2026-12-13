"""Migración y deduplicación idempotente de memoria durable hacia `harness-memory`."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Iterable

from harness.context.memory import MemoryFact, MemoryStore, _parse_fact_md, _safe_id

_SKIP_FILENAMES = frozenset({"index.md", "memory.md", "readme.md"})
_SKIP_DIR_NAMES = frozenset({"_archive", ".git", "__pycache__"})


def _parse_loose_markdown(md_file: Path, source_root: Path) -> MemoryFact | None:
    raw = md_file.read_text(encoding="utf-8", errors="replace").strip()
    if not raw:
        return None
    parsed = _parse_fact_md(raw)
    if parsed is not None:
        return parsed

    lines = raw.splitlines()
    title = md_file.stem
    body_text = raw
    if lines[0].startswith("# "):
        title = lines[0][2:].strip() or md_file.stem
        body_text = "\n".join(lines[1:]).strip() or title

    rel_parts = md_file.relative_to(source_root).parts
    domain = rel_parts[0] if len(rel_parts) > 1 else "general"
    return MemoryFact(
        id=_safe_id(md_file.stem),
        title=title,
        domain=domain,
        body=body_text,
        tags=(),
    )


def migrate_memory_dirs(
    source_dirs: Iterable[Path],
    target_facts_dir: Path,
    *,
    retired_domains: Iterable[str] = (),
    retired_tokens: Iterable[str] = (),
    dry_run: bool = False,
) -> dict[str, Any]:
    """Migra hechos Markdown externos filtrando entidades retiradas (incluyendo body)."""
    doms = {d.strip().lower() for d in retired_domains if str(d).strip()}
    tok_pats = [
        re.compile(r"(?<![A-Za-z0-9])" + re.escape(t.strip()) + r"(?![A-Za-z0-9])", re.IGNORECASE)
        for t in retired_tokens
        if str(t).strip()
    ]

    store = MemoryStore(target_facts_dir)
    seen_hashes: set[str] = set()
    seen_ids: set[str] = set()
    for existing in store.load_all():
        seen_ids.add(existing.id)
        norm_body = " ".join(existing.body.split()).encode("utf-8")
        seen_hashes.add(hashlib.sha256(norm_body).hexdigest())

    scanned = 0
    migrated = 0
    skipped_retired = 0
    skipped_duplicate = 0
    migrated_ids: list[str] = []

    for src_root_raw in source_dirs:
        src_root = Path(src_root_raw).resolve()
        if not src_root.is_dir():
            continue
        for md_file in sorted(src_root.rglob("*.md")):
            if any(part.lower() in _SKIP_DIR_NAMES for part in md_file.parts):
                continue
            if md_file.name.lower() in _SKIP_FILENAMES:
                continue
            scanned += 1
            fact = _parse_loose_markdown(md_file, src_root)
            if fact is None:
                continue

            tags_str = " ".join(fact.tags)
            is_ret = fact.domain.lower() in doms or any(
                pat.search(fact.id)
                or pat.search(fact.title)
                or pat.search(tags_str)
                or pat.search(fact.body)
                for pat in tok_pats
            )
            if is_ret:
                skipped_retired += 1
                continue

            norm_hash = hashlib.sha256(" ".join(fact.body.split()).encode("utf-8")).hexdigest()
            if fact.id in seen_ids or norm_hash in seen_hashes:
                skipped_duplicate += 1
                continue

            seen_ids.add(fact.id)
            seen_hashes.add(norm_hash)
            migrated += 1
            migrated_ids.append(fact.id)
            if not dry_run:
                store.save(fact)

    purged: list[str] = []
    if not dry_run:
        purged = store.purge_retired(doms, retired_tokens, dry_run=False, include_body=True)
        store.rebuild_index(exclude_domains=doms)

    return {
        "scanned": scanned,
        "migrated": migrated,
        "skipped_retired": skipped_retired,
        "skipped_duplicate": skipped_duplicate,
        "purged_existing": len(purged),
        "migrated_ids": migrated_ids,
        "dry_run": dry_run,
    }
