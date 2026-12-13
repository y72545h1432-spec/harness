"""Nota de Antigravity en la ronda 10: las cabeceras del recordatorio nombraban `buzon\\vetos.json` aunque el veto
viniera del compilado o de `OwnerStore`. La cabecera no nombra ninguna fuente; cada línea lleva su id."""
from __future__ import annotations

import json
from pathlib import Path

from harness.governance.owner import VetoReminder
from harness.tools.events import EventType


def _write(p: Path, data) -> Path:
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def test_la_cabecera_no_atribuye_el_veto_compilado_al_buzon(tmp_path):
    comp = _write(tmp_path / "comp.json",
                  [{"id": "DEC-900", "text": "zork retirado", "pattern": "zork", "active": True}])
    buzon = _write(tmp_path / "buzon.json", [])
    r = VetoReminder(tmp_path / "state", compiled_vetos_path=comp, buzon_path=buzon)
    txt = r(EventType.SESSION_START, "s1")
    assert "DEC-900" in txt and "ACTIVE RESTRICTIONS" in txt and "VERIFIED VETOES OF THE OWNER" not in txt
    assert "buzon" not in txt.lower()
    _write(comp, [{"id": "DEC-900", "text": "zork retirado", "pattern": "zork", "active": True},
                  {"id": "DEC-901", "text": "otro", "pattern": "otro", "active": True}])
    txt = r(EventType.PRE_PROMPT, "s1")
    assert "NEW RESTRICTION" in txt and "DEC-901" in txt and "buzon" not in txt.lower()
