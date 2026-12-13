"""SIM owner_turn_interactive: la reproducción mide sobre transcripts sintéticos y no copia texto a la salida."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from harness.__main__ import main
from harness.verification.sim_owner_turns import (
    OWNER_TURN_SIM_ENTRIES, SIM_ID, recent_transcripts, replay, sim_entry_with_outcome,
)

SECRET = "frase-" + "que-no-debe-salir-en-la-salida"


def _m(text, origin="human", entry="claude-desktop", **kw) -> str:
    ev = {"type": "user", "message": {"role": "user", "content": text}, "entrypoint": entry, "isSidechain": False,
          "isCompactSummary": False, **kw}
    if origin:
        ev["turnOrigin"] = origin
    return json.dumps(ev)


def _proj(tmp_path: Path) -> Path:
    d = tmp_path / "projects" / "p"
    d.mkdir(parents=True)
    lines = [_m(SECRET + " uno"), _m("aviso", origin="task_notification"), _m("par", origin="peer"),
             _m("rutina", entry="sdk-cli"), _m("resumen", isCompactSummary=True), _m("lateral", isSidechain=True),
             _m(SECRET + " dos")]
    (d / "s.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return tmp_path / "projects"


def test_replay_clasifica_y_mide(tmp_path):
    root = _proj(tmp_path)
    res = replay(recent_transcripts(10, root))
    assert res["human_interactive"] == 2 and res["human_as_owner"] == 2 and res["human_as_owner_pct"] == 100.0
    assert res["non_owner_total"] == 5 and res["non_owner_as_owner"] == 0
    assert res["before_cut"]["human"] == {"human->pending": 2}
    assert res["before_cut"]["non_owner_by_result"].get("rejected") == 1  # sdk-cli lo rechaza por el entorno
    assert all(res["targets"].values())
    assert SECRET not in json.dumps(res)


def test_comando_no_imprime_texto_y_la_ficha_nace_pendiente(tmp_path, capsys, monkeypatch):
    root = _proj(tmp_path)
    monkeypatch.setattr("harness.verification.sim_owner_turns.Path.home", lambda: tmp_path)
    (tmp_path / ".claude").mkdir()
    shutil.copytree(root, tmp_path / ".claude" / "projects")
    assert main(["sim", "owner-turns", "--limit", "5", "--json"]) == 0
    out = capsys.readouterr().out
    assert SECRET not in out and json.loads(out)["sim_id"] == SIM_ID
    assert OWNER_TURN_SIM_ENTRIES[0].id == SIM_ID and OWNER_TURN_SIM_ENTRIES[0].status == "pending"
    ok = sim_entry_with_outcome(replay(recent_transcripts(10, root)))
    assert ok.status == "active" and "100.0 %" in ok.observed_outcome
