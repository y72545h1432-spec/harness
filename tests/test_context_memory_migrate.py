from __future__ import annotations

from pathlib import Path

from harness.context.memory import MemoryFact, MemoryStore, format_recall_snippet
from harness.context.memory_migrate import migrate_memory_dirs
from harness.governance.policy import sweep_ghosts
from harness.context.sim import SimStore  # noqa: F401


def test_memory_migration_filters_retired_including_body_and_deduplicates(tmp_path: Path) -> None:
    src_a = tmp_path / "corpus_a"
    src_b = tmp_path / "corpus_b"
    (src_a / "demo").mkdir(parents=True)
    (src_a / "legacy").mkdir(parents=True)
    (src_b / "demo").mkdir(parents=True)

    (src_a / "demo" / "demo-ok.md").write_text(
        "---\nid: demo-ok\ntitle: Flujo Demo\ndomain: demo\ntags: [video]\n---\n\nPlan activo de Demo.\n",
        encoding="utf-8",
    )
    # Duplicado exacto en src_b -> debe omitirse
    (src_b / "demo" / "demo-dup.md").write_text(
        "# Copia exacta\nPlan activo de Demo.\n",
        encoding="utf-8",
    )
    # Ficha cuyo body menciona un token retirado -> filtrada
    (src_a / "legacy" / "vieja-body.md").write_text(
        "---\nid: vieja-body\ntitle: Config inocua\ndomain: general\ntags: [cfg]\n---\n\nUsar ghosttool en cron.\n",
        encoding="utf-8",
    )
    # Ficha de dominio retirado -> filtrada
    (src_a / "legacy" / "old-proj.md").write_text(
        "---\nid: old-proj\ntitle: Vieja\ndomain: ghostdom\ntags: []\n---\n\nSin cuerpo.\n",
        encoding="utf-8",
    )

    target_facts = tmp_path / "target" / "facts"
    filters_file = tmp_path / "catalog_filters.json"
    filters_file.write_text(
        '{"retired_topics": [{"topic_key": "proj.ghost", "ghost_tokens": ["ghosttool"]}]}',
        encoding="utf-8",
    )

    report = migrate_memory_dirs(
        [src_a, src_b],
        target_facts,
        retired_domains=("ghostdom",),
        retired_tokens=("ghosttool",),
    )
    assert report["migrated"] == 1
    assert report["skipped_retired"] == 2
    assert report["skipped_duplicate"] == 1

    hits = sweep_ghosts(target_facts, filters_file)
    assert hits == []

    store = MemoryStore(target_facts)
    snippet = format_recall_snippet(store.search("Demo", limit=3), max_tokens=150)
    assert "demo-ok" in snippet and len(snippet) <= 600
