"""Memoria durable híbrida con índice acotado en presupuesto."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_id(fact_id: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", fact_id.strip()).strip("-")
    if not cleaned:
        raise ValueError("MemoryFact.id cannot be empty")
    return cleaned


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9áéíóúüñ]+", text.lower())


@dataclass(frozen=True)
class MemoryFact:
    """Hecho durable almacenado como ficha Markdown con frontmatter."""

    id: str
    title: str
    domain: str
    body: str
    tags: tuple[str, ...] = ()
    updated_at: str = field(default_factory=_utc_now_iso)


def _format_fact_md(fact: MemoryFact) -> str:
    tags_str = ", ".join(fact.tags)
    return (
        "---\n"
        f"id: {fact.id}\n"
        f"title: {fact.title}\n"
        f"domain: {fact.domain}\n"
        f"tags: [{tags_str}]\n"
        f"updated_at: {fact.updated_at}\n"
        "---\n\n"
        f"{fact.body.rstrip()}\n"
    )


def _parse_fact_md(raw: str) -> MemoryFact | None:
    if not raw.startswith("---"):
        return None
    parts = raw.split("---", 2)
    if len(parts) < 3:
        return None
    meta_block, body = parts[1], parts[2].strip()
    meta: dict[str, str] = {}
    for line in meta_block.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        meta[k.strip()] = v.strip()
    fact_id = meta.get("id", "")
    if not fact_id:
        return None
    raw_tags = meta.get("tags", "").strip()
    if raw_tags.startswith("[") and raw_tags.endswith("]"):
        raw_tags = raw_tags[1:-1]
    tags = tuple(t.strip() for t in raw_tags.split(",") if t.strip())
    return MemoryFact(
        id=fact_id,
        title=meta.get("title", fact_id),
        domain=meta.get("domain", "general"),
        body=body,
        tags=tags,
        updated_at=meta.get("updated_at", ""),
    )


class MemoryStore:
    """Almacén en Markdown de hechos durables con búsqueda léxica ponderada."""

    def __init__(self, facts_dir: Path, max_index_bytes: int = 19000) -> None:
        self.facts_dir = Path(facts_dir).resolve()
        self.max_index_bytes = max_index_bytes

    def save(self, fact: MemoryFact) -> Path:
        safe = _safe_id(fact.id)
        self.facts_dir.mkdir(parents=True, exist_ok=True)
        target = self.facts_dir / f"{safe}.md"
        tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        tmp.write_text(_format_fact_md(fact), encoding="utf-8")
        tmp.replace(target)
        return target

    def load_all(self) -> list[MemoryFact]:
        if not self.facts_dir.is_dir():
            return []
        facts: list[MemoryFact] = []
        for md_file in sorted(self.facts_dir.glob("*.md")):
            if md_file.name.lower() == "index.md":
                continue
            parsed = _parse_fact_md(md_file.read_text(encoding="utf-8"))
            if parsed is not None:
                facts.append(parsed)
        return facts

    def get(self, fact_id: str) -> MemoryFact | None:
        safe = _safe_id(fact_id)
        target = self.facts_dir / f"{safe}.md"
        if not target.is_file():
            return None
        return _parse_fact_md(target.read_text(encoding="utf-8"))

    def search(self, query: str, limit: int = 5) -> list[tuple[MemoryFact, float]]:
        q_clean = query.strip().lower()
        q_tokens = _tokenize(q_clean)
        if not q_tokens:
            return []

        scored: list[tuple[MemoryFact, float]] = []
        for fact in self.load_all():
            title_toks = _tokenize(fact.title)
            tag_toks = _tokenize(" ".join(fact.tags))
            body_toks = _tokenize(fact.body)

            score = 0.0
            for tok in q_tokens:
                score += 3.0 * title_toks.count(tok)
                score += 2.0 * tag_toks.count(tok)
                score += 1.0 * body_toks.count(tok)

            full_text = f"{fact.title}\n{' '.join(fact.tags)}\n{fact.body}".lower()
            if q_clean and q_clean in full_text:
                score += 5.0

            if score > 0.0:
                scored.append((fact, score))

        scored.sort(key=lambda pair: (-pair[1], pair[0].id))
        return scored[:limit]

    def rebuild_index(self, *, exclude_domains: Iterable[str] = ()) -> Path:
        self.facts_dir.mkdir(parents=True, exist_ok=True)
        excluded = {d.strip().lower() for d in exclude_domains if str(d).strip()}
        facts = sorted(
            (f for f in self.load_all() if f.domain.lower() not in excluded),
            key=lambda f: (f.domain.lower(), f.title.lower(), f.id),
        )
        header = "# Index of the durable memory\n\n"
        notice = "\n> [TRUNCATED: the index reached its size limit]\n"
        lines: list[str] = [header]
        current_bytes = len(header.encode("utf-8"))
        notice_bytes = len(notice.encode("utf-8"))

        for fact in facts:
            entry_line = f"- **[{fact.domain}]** `{fact.id}` — {fact.title}\n"
            entry_bytes = len(entry_line.encode("utf-8"))
            if current_bytes + entry_bytes + notice_bytes > self.max_index_bytes:
                lines.append(notice)
                break
            lines.append(entry_line)
            current_bytes += entry_bytes

        target = self.facts_dir / "index.md"
        content = "".join(lines)
        tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(target)
        return target

    def purge_retired(
        self,
        retired_domains: Iterable[str],
        retired_tokens: Iterable[str] = (),
        *,
        dry_run: bool = True,
        include_body: bool = False,
    ) -> list[str]:
        """Archiva (reversible a `_archive/`) fichas de dominios o tokens retirados y reconstruye índice."""
        doms = {d.strip().lower() for d in retired_domains if str(d).strip()}
        tok_pats = [
            re.compile(r"(?<![A-Za-z0-9])" + re.escape(t.strip()) + r"(?![A-Za-z0-9])", re.IGNORECASE)
            for t in retired_tokens
            if str(t).strip()
        ]
        matched_ids: list[str] = []
        archive_dir = self.facts_dir / "_archive"
        for fact in self.load_all():
            is_retired = fact.domain.lower() in doms
            if not is_retired and tok_pats:
                tags_text = " ".join(fact.tags)
                is_retired = any(
                    pat.search(fact.id)
                    or pat.search(fact.title)
                    or pat.search(tags_text)
                    or (include_body and pat.search(fact.body))
                    for pat in tok_pats
                )
            if not is_retired:
                continue
            matched_ids.append(fact.id)
            if not dry_run:
                src = self.facts_dir / f"{_safe_id(fact.id)}.md"
                if src.is_file():
                    archive_dir.mkdir(parents=True, exist_ok=True)
                    src.replace(archive_dir / src.name)
        if not dry_run:
            self.rebuild_index(exclude_domains=doms)
        return matched_ids


def format_recall_snippet(
    results: Sequence[tuple[MemoryFact, float]],
    *,
    max_tokens: int = 150,
) -> str:
    """Formatea resultados de memoria acotados en presupuesto (~4 chars/token)."""
    if not results or max_tokens <= 0:
        return ""
    budget_chars = max(80, max_tokens * 4)
    lines: list[str] = ["[memory]"]
    used = len(lines[0])
    for fact, _score in results:
        excerpt = " ".join(fact.body.split())[:100]
        item = f"- [{fact.domain}] {fact.title} (`{fact.id}`): {excerpt}"
        if used + 1 + len(item) > budget_chars:
            break
        lines.append(item)
        used += 1 + len(item)
    return "\n".join(lines) if len(lines) > 1 else ""
