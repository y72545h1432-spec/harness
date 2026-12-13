"""Self-Improvement Memory (SIM, Google arXiv:2611.18856)."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class SimEntry:
    """Ficha estructurada del porqué y condición de retiro de una pieza del arnés."""

    id: str
    layer: str
    component: str
    problem: str
    change_summary: str
    prediction: str
    observed_outcome: str
    model_version: str
    retire_when: str
    status: str = "active"
    created_at: str = field(default_factory=_utc_now_iso)


# `pendiente` es como lo dicen las fichas escritas antes de pasar los textos a inglés.
_PENDING = re.compile(r"(?i)pending|pendiente")


class SimStore:
    """Almacén JSONL append-only para entradas SIM."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def append(self, entry: SimEntry) -> None:
        if not entry.id.strip():
            raise ValueError("SimEntry.id cannot be empty")
        if not entry.prediction.strip():
            raise ValueError(f"{entry.id}: prediction cannot be empty (write it BEFORE you measure)")
        outcome = entry.observed_outcome.strip()
        if not outcome:
            raise ValueError(f"{entry.id}: observed_outcome cannot be empty; if it is not measured yet, write `pending: <why>`")
        pending = _PENDING.match(outcome)
        if pending:
            if not outcome[pending.end():].lstrip(" :.,;-\t\n"):
                raise ValueError(f"{entry.id}: a pending card must say why (`pending: <why>`)")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(asdict(entry), ensure_ascii=False) + "\n")

    def load_all(self) -> list[SimEntry]:
        if not self.path.is_file():
            return []
        entries: list[SimEntry] = []
        for raw_line in self.path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            data = json.loads(line)
            entries.append(SimEntry(**data))
        return entries

    def get(self, sim_id: str) -> SimEntry | None:
        latest: SimEntry | None = None
        for entry in self.load_all():
            if entry.id == sim_id:
                latest = entry
        return latest

    def active_for(self, component: str) -> list[SimEntry]:
        by_id: dict[str, SimEntry] = {}
        for entry in self.load_all():
            by_id[entry.id] = entry
        return [
            entry
            for entry in by_id.values()
            if entry.status == "active" and entry.component == component
        ]

    def reference_model(self, configured: str | None = None) -> str | None:
        """El modelo con el que se decide qué ficha está medida con otro: el de la config o el de la ficha más nueva, nunca
        uno escrito en el código, que con el modelo siguiente daría por caducadas todas."""
        newest = max(self.load_all(), key=lambda e: e.created_at, default=None)
        return configured or (newest.model_version if newest else None)

    def retirement_candidates(self, current_model: str | None) -> list[SimEntry]:
        """Devuelve piezas activas medidas en otro modelo que tienen criterio de retiro. Sin modelo, ninguna."""
        if current_model is None:
            return []
        by_id: dict[str, SimEntry] = {}
        for entry in self.load_all():
            by_id[entry.id] = entry
        return [
            entry
            for entry in by_id.values()
            if entry.status == "active"
            and entry.model_version != current_model
            and bool(entry.retire_when.strip())
        ]
