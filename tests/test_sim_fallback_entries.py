"""Las fichas `SimEntry` que trae el código son el respaldo de `knowledge/guards/sim.jsonl`: las lee quien abre el
código o `sim seed` cuando falta la ficha. Que un desconocido las entienda (sin códigos de trabajo internos) y que no
digan otra cosa que la ficha del repo, que es la fuente."""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from pathlib import Path

import pytest

from harness.context.master_watch import MASTER_WATCH_SIM_ENTRIES
from harness.context.tablero_brief import TABLERO_SIM_ENTRIES
from harness.governance.guards import EXTENDED_SIM_ENTRIES
from harness.governance.prepush import PREPUSH_SIM_ENTRIES
from harness.governance.refs_watch import REFS_WATCH_SIM_ENTRIES
from harness.verification.sim_owner_turns import OWNER_TURN_SIM_ENTRIES

REPO = Path(__file__).resolve().parents[1]
_PROSE = ("layer", "component", "problem", "change_summary", "prediction", "observed_outcome", "retire_when",
          "model_version")
# Códigos de trabajo que solo entiende quien estuvo: tareas (N5, U3, T4, A5), oleadas, decisiones y vetos del dueño.
_JARGON = re.compile(r"\b(?:[NUTGAPB]\d+[a-z]?|DEC-\d+|V\d{3}|E\d{3})\b|\b(?i:wave|ola)\s+\d")

ENTRIES = (EXTENDED_SIM_ENTRIES + OWNER_TURN_SIM_ENTRIES + PREPUSH_SIM_ENTRIES + REFS_WATCH_SIM_ENTRIES
           + TABLERO_SIM_ENTRIES + MASTER_WATCH_SIM_ENTRIES)
CARDS = {c["id"]: c for c in map(json.loads, (REPO / "knowledge" / "guards" / "sim.jsonl").read_text(
    encoding="utf-8").splitlines())}


def test_the_jargon_detector_fires_and_leaves_plain_text_alone():
    assert all(_JARGON.search(t) for t in ("N5, 2026-11-30", "U3: it fails", "Built in wave 2.4", "see DEC-084",
                                           "V003 renamed V999", "N4b (2026-11-30)", "G11/nonces"))
    assert not any(_JARGON.search(t) for t in ("p90 0.28 ms", "SIM-029", "1,500 real commands", "Python 3.12",
                                               "16 MB", "UTF-8", "a.sh", "x2", "p50 8.7 ms"))


@pytest.mark.parametrize("entry", ENTRIES, ids=[e.id for e in ENTRIES])
def test_fallback_entry_has_no_internal_codes(entry):
    hits = {f: m.group(0) for f in _PROSE if (m := _JARGON.search(str(getattr(entry, f))))}
    assert hits == {}


CARDED = [e for e in ENTRIES if e.id in CARDS]


def test_most_fallbacks_have_a_card():
    assert len(CARDED) >= 15


@pytest.mark.parametrize("entry", CARDED, ids=[e.id for e in CARDED])
def test_fallback_entry_says_what_its_card_says(entry):
    """`sim measure` solo cambia las cifras de la ficha, nunca su prosa: si la prosa cambia, cambia también aquí."""
    code = asdict(entry)
    assert {f: code[f] for f in _PROSE} == {f: CARDS[entry.id].get(f) for f in _PROSE}
