from __future__ import annotations

from pathlib import Path

from harness.context.agency import ContextItem, prune_context_items
from harness.context.memory import MemoryFact, MemoryStore


def test_memory_store_save_load_and_get(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "facts")
    f1 = MemoryFact(
        id="regla-23-autonomia",
        title="Aplicar lo reversible, proponer lo irreversible",
        domain="ecosystem",
        body="Cambios en git se aplican y se reportan; borrar o publicar espera al dueño.",
        tags=("autonomia", "git"),
    )
    store.save(f1)
    loaded = store.load_all()
    assert len(loaded) == 1
    assert store.get("regla-23-autonomia") == f1
    assert store.get("inexistente") is None


def test_memory_store_search_prefers_title_and_exact_phrase(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "facts")
    store.save(
        MemoryFact(
            id="f-body",
            title="Nota general",
            domain="general",
            body="Aqui mencionamos precio fundador una vez.",
            tags=("varios",),
        )
    )
    store.save(
        MemoryFact(
            id="f-title",
            title="Precio fundador aprobado",
            domain="demo",
            body="Precio fundador de Demo: 59.900 mensual.",
            tags=("demo", "precio fundador"),
        )
    )
    hits = store.search("precio fundador", limit=5)
    assert len(hits) == 2
    assert hits[0][0].id == "f-title"
    assert hits[0][1] > hits[1][1]


def test_memory_store_rebuild_index_enforces_byte_budget(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "facts", max_index_bytes=260)
    for idx in range(15):
        store.save(
            MemoryFact(
                id=f"fact-{idx:02d}",
                title=f"Hecho durable numero {idx:02d} con titulo largo",
                domain="ecosystem",
                body="Contenido.",
            )
        )
    idx_path = store.rebuild_index()
    raw = idx_path.read_text(encoding="utf-8")
    assert len(raw.encode("utf-8")) <= 260
    assert "TRUNCATED" in raw


def test_prune_context_items_keeps_pinned_and_newest_within_budget() -> None:
    items = [
        ContextItem("sys", "S" * 40, pinned=True),
        ContextItem("old-1", "A" * 50, pinned=False),
        ContextItem("old-2", "B" * 30, pinned=False),
        ContextItem("new-1", "C" * 35, pinned=False),
        ContextItem("new-2", "D" * 20, pinned=False),
    ]
    report = prune_context_items(items, max_total_chars=100)
    kept_ids = [it.id for it in report.kept]
    assert kept_ids == ["sys", "new-1", "new-2"]
    assert report.dropped_ids == ("old-1", "old-2")
    assert report.saved_chars == 80
