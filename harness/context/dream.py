"""Motor de consolidación nocturna (`dream`) con blindaje TrustMem, taint y aprobación #28."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from harness.context.memory import MemoryFact, MemoryStore

VALID_DREAM_STATUSES: tuple[str, ...] = ("pending", "promoted", "rejected")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class DreamProposal:
    """Propuesta generada durante consolidación offline pendiente de verificación y OK."""

    id: str
    title: str
    domain: str
    body: str
    citations: tuple[str, ...] = ()
    taint: str = "trusted_local"
    status: str = "pending"
    topic_key: str = ""
    proposed_value: str = ""
    created_at: str = field(default_factory=_utc_now_iso)


_CITE_RE = re.compile(r"^(?P<path>.+?)(?::(?P<line>\d+))?$")


_TRANSCRIPT_CITE_RE = re.compile(r"^transcript:(?P<id>[\w-]+)#L(?P<line>\d+)$")


def citation_resolves(cite: str, roots: Iterable[Path]) -> bool:
    """Una cita local vale si existe: `ruta[:línea]` (absoluta o bajo una raíz, con la línea dentro del fichero) o
    `transcript:<id>#L<n>` (un `<id>.jsonl` bajo `<raíz>/.claude/projects` con al menos n líneas)."""
    cite = str(cite).strip()
    roots = [Path(r) for r in roots]
    t = _TRANSCRIPT_CITE_RE.match(cite)
    if t:
        hits = [f for r in roots for f in (r / ".claude" / "projects").glob(f"*/{t.group('id')}.jsonl")]
        return any(citation_resolves(f"{f}:{t.group('line')}", []) for f in hits)
    m = _CITE_RE.match(cite)
    if not m or "://" in cite:
        return False
    raw = Path(m.group("path"))
    candidates = [raw] if raw.is_absolute() else [r / raw for r in roots]
    for cand in candidates:
        if not cand.is_file():
            continue
        if m.group("line") is None:
            return True
        n = int(m.group("line"))
        try:
            with cand.open(encoding="utf-8", errors="replace") as fh:
                total = sum(1 for _ in fh)
        except OSError:
            continue
        if 1 <= n <= total:
            return True
    return False


def validate_proposal(
    proposal: DreamProposal,
    *,
    active_topics: Mapping[str, str] | Iterable[tuple[str, str]] = (),
    retired_tokens: Iterable[str] = (),
    cite_roots: Iterable[Path] | None = None,
) -> tuple[bool, str]:
    """Valida citas verificables, origen confiable, cero fantasmas y cero contradicciones."""
    if proposal.taint == "untrusted_external":
        return False, "Proposal rejected: its source is not trusted (taint=untrusted_external)"
    clean_cites = [str(c).strip() for c in proposal.citations if str(c).strip()]
    if not clean_cites:
        return False, "Proposal rejected: it needs at least one citation that can be checked"
    if cite_roots is not None:
        roots = [Path(r) for r in cite_roots]
        bad = [c for c in clean_cites if not citation_resolves(c, roots)]
        if bad:
            return False, f"Proposal rejected: it cites something that does not exist on this machine ({bad[0]})"

    for tok in retired_tokens:
        clean_tok = str(tok).strip()
        if not clean_tok:
            continue
        pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(clean_tok) + r"(?![A-Za-z0-9])", re.IGNORECASE)
        if pat.search(proposal.title) or pat.search(proposal.body):
            return False, f"Proposal rejected: it mentions a retired topic ({clean_tok})"

    topics_map = dict(active_topics) if not isinstance(active_topics, Mapping) else dict(active_topics)
    if proposal.topic_key and proposal.topic_key in topics_map:
        expected = str(topics_map[proposal.topic_key]).strip().lower()
        proposed = (proposal.proposed_value or "").strip().lower()
        if proposed and proposed != expected:
            return (
                False,
                f"Contradiction: {proposal.topic_key} is '{expected}' and the proposal says '{proposed}'",
            )
    return True, "Valid proposal"


class DreamStagingStore:
    """Almacén staging de propuestas `C-AAAAMMDD-NN` previo a promoción atómica."""

    def __init__(self, staging_dir: Path) -> None:
        self.staging_path = Path(staging_dir).resolve() / "proposals.json"

    def _read_all(self) -> list[DreamProposal]:
        if not self.staging_path.is_file():
            return []
        raw = json.loads(self.staging_path.read_text(encoding="utf-8"))
        return [
            DreamProposal(
                id=str(item["id"]),
                title=str(item["title"]),
                domain=str(item["domain"]),
                body=str(item["body"]),
                citations=tuple(item.get("citations") or ()),
                taint=str(item.get("taint", "trusted_local")),
                status=str(item.get("status", "pending")),
                topic_key=str(item.get("topic_key", "")),
                proposed_value=str(item.get("proposed_value", "")),
                created_at=str(item.get("created_at") or ""),
            )
            for item in raw
        ]

    def _write_all(self, items: list[DreamProposal]) -> None:
        self.staging_path.parent.mkdir(parents=True, exist_ok=True)
        payload = []
        for item in items:
            d = asdict(item)
            d["citations"] = list(item.citations)
            payload.append(d)
        tmp = self.staging_path.with_name(f".{self.staging_path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.staging_path)

    def stage(self, proposal: DreamProposal) -> None:
        items = [x for x in self._read_all() if x.id != proposal.id]
        items.append(proposal)
        self._write_all(items)

    def list_pending(self) -> list[DreamProposal]:
        return [x for x in self._read_all() if x.status == "pending"]

    def promote_approved(
        self,
        proposal_id: str,
        memory_store: MemoryStore,
        *,
        approval_phrase: str,
        approval_turn_hash: str = "",
        verify_owner_quote: Callable[[str, str], bool] | None = None,
        on_approval: Callable[[str, str], None] | None = None,
        active_topics: Mapping[str, str] | Iterable[tuple[str, str]] = (),
        retired_tokens: Iterable[str] = (),
        cite_roots: Iterable[Path] | None = None,
    ) -> Path:
        """Promueve propuesta validada tras aprobación explícita del dueño (#28).

        La aprobación vale solo si `verify_owner_quote(frase, hash_del_turno)` confirma que la frase está en un
        turno del dueño. La función la inyecta el llamador (la CLI usa `governance.owner_turns`; `context` no puede
        importar de `governance`). Sin verificador, sin hash o con frase no confirmada, no se promueve (falla cerrado).
        """
        phrase = (approval_phrase or "").strip()
        if not phrase:
            raise ValueError("Promoting needs your exact words of approval")
        if verify_owner_quote is None:
            raise ValueError("Cannot check that the approval is yours: there is no reader of your messages")
        turn_hash = (approval_turn_hash or "").strip()
        if not turn_hash:
            raise ValueError("The approval must cite the hash of your message that contains the words")
        if not verify_owner_quote(phrase, turn_hash):
            raise ValueError(
                "No message of yours with that hash contains those words: not promoted"
            )

        items = self._read_all()
        target: DreamProposal | None = None
        for it in items:
            if it.id == proposal_id:
                target = it
                break
        if target is None:
            raise KeyError(f"Dream proposal not found: {proposal_id}")

        ok, reason = validate_proposal(
            target,
            active_topics=active_topics,
            retired_tokens=retired_tokens,
            cite_roots=cite_roots,
        )
        if not ok:
            raise ValueError(reason)

        if on_approval is not None:
            on_approval(target.id, phrase)

        fact_body = (
            f"{target.body.rstrip()}\n\nCitations: {', '.join(target.citations)}\nApproval: {phrase}"
        )
        saved_path = memory_store.save(
            MemoryFact(
                id=target.id,
                title=target.title,
                domain=target.domain,
                body=fact_body,
                tags=("dream", target.domain),
            )
        )
        memory_store.rebuild_index()

        updated = [
            DreamProposal(
                id=it.id,
                title=it.title,
                domain=it.domain,
                body=it.body,
                citations=it.citations,
                taint=it.taint,
                status="promoted" if it.id == proposal_id else it.status,
                topic_key=it.topic_key,
                proposed_value=it.proposed_value,
                created_at=it.created_at,
            )
            for it in items
        ]
        self._write_all(updated)
        return saved_path
