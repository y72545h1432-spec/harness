"""Hooks simultáneos (Claude Code lanza varios a la vez) chocaban al reescribir `logs/daily/<día>.json`.

En Windows el `replace` daba «Acceso denegado» y el hook negaba un Read legítimo: registrar nunca puede cambiar
la decisión, y los escritores simultáneos no pueden perder llamadas del agregado diario (las cifras de las SIM).
"""
from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

from harness.__main__ import main
from harness.observability.telemetry import TelemetryStore

REPO = Path(__file__).resolve().parents[1]


def _isolate(monkeypatch, tmp_path: Path) -> None:
    for var, sub in (("HARNESS_STATE_ROOT", "state"), ("HARNESS_STATE_DIR", "state"), ("HARNESS_MEMORY_ROOT", "memory"),
                     ("HARNESS_DATA_ROOT", "data"), ("LOCALAPPDATA", "localappdata")):
        monkeypatch.setenv(var, str(tmp_path / sub))


def test_si_falla_la_telemetria_el_hook_no_niega(monkeypatch, capsys, tmp_path):
    _isolate(monkeypatch, tmp_path)

    def boom(self, event):  # lo que hacía Windows con dos `replace` a la vez
        raise PermissionError(5, "Acceso denegado", str(tmp_path / "state" / "logs" / "daily" / "x.json"))

    monkeypatch.setattr(TelemetryStore, "record", boom)
    payload = {"tool_name": "Read", "tool_input": {"file_path": str(REPO / "README.md")}, "cwd": str(REPO),
               "session_id": "t", "hook_event_name": "PreToolUse"}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    rc = main(["hook", "claude-code", "PreToolUse"])
    out, err = capsys.readouterr()
    assert rc == 0, err
    data = json.loads(out) if out.strip() else {}
    assert (data.get("hookSpecificOutput") or {}).get("permissionDecision") != "deny"
    assert "telemetr" in err.lower()  # el fallo se avisa, no se calla


CHILD = r"""
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from harness.observability.telemetry import GuardMetricEvent, TelemetryStore
from harness.tools.events import DecisionKind
store = TelemetryStore(Path(sys.argv[2]))
for _ in range(int(sys.argv[3])):
    store.record(GuardMetricEvent("hook:pre_tool", DecisionKind.ALLOW, 1.0, day="2026-12-03"))
"""


def test_escritores_simultaneos_no_pierden_llamadas(tmp_path):
    procs, per = 8, 15
    ps = [subprocess.Popen([sys.executable, "-X", "utf8", "-c", CHILD, str(REPO), str(tmp_path), str(per)],
                           stderr=subprocess.PIPE, text=True, encoding="utf-8") for _ in range(procs)]
    errs = [p.communicate(timeout=120)[1] for p in ps]
    assert all(p.returncode == 0 for p in ps), [e[-400:] for e in errs if e]
    s = TelemetryStore(tmp_path).summarize_day("2026-12-03")["hook:pre_tool"]
    assert s.calls == procs * per
    assert not list((tmp_path / "daily").glob("*.tmp")) and not list((tmp_path / "daily").glob("*.lock"))
