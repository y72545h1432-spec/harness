"""C2: la compactacion Agency de PostToolUse queda apagada salvo HARNESS_AGENCY=1 (SPEC B08), y con ella hay retencion."""
from __future__ import annotations

import os
import time
from pathlib import Path

from harness.context.agency import prune_outputs_cache
from harness.governance.bridge import handle_runtime_event
from harness.governance.registry import GuardRegistry
from harness.tools.events import EventType, RuntimeKind

LONG = "\n".join(f"line-{i:03d}" for i in range(250))
PAYLOAD = {"toolCall": {"name": "run_command", "args": {"CommandLine": "echo x"}}, "tool_output": LONG}


def _post(tmp_path: Path):
    return handle_runtime_event(
        RuntimeKind.ANTIGRAVITY,
        EventType.POST_TOOL,
        PAYLOAD,
        GuardRegistry(),
        cache_dir=tmp_path / "cache",
        max_output_chars=400,
    )


def test_por_defecto_no_compacta_ni_escribe_ni_devuelve_la_clave(tmp_path, monkeypatch):
    monkeypatch.delenv("HARNESS_AGENCY", raising=False)
    code, resp = _post(tmp_path)
    assert code == 0
    assert "agency" not in resp
    assert not (tmp_path / "cache").exists()


def test_agency_distinto_de_uno_sigue_apagada(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_AGENCY", "0")
    _, resp = _post(tmp_path)
    assert "agency" not in resp
    assert not (tmp_path / "cache").exists()


def test_con_flag_vuelve_la_conducta_actual(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_AGENCY", "1")
    _, resp = _post(tmp_path)
    assert resp["agency"]["saved_chars"] > 0
    assert Path(resp["agency"]["artifact_path"]).is_file()


def test_con_flag_la_retencion_borra_lo_viejo_y_lo_que_pasa_de_500(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_AGENCY", "1")
    cache = tmp_path / "cache"
    cache.mkdir()
    old = cache / "Bash_old000000000.txt"
    old.write_text("viejo", encoding="utf-8")
    eight_days = time.time() - 8 * 86400
    os.utime(old, (eight_days, eight_days))
    _post(tmp_path)
    assert not old.exists()


def test_prune_tope_de_500_ficheros_conserva_los_mas_nuevos(tmp_path):
    now = time.time()
    for i in range(520):
        f = tmp_path / f"t_{i:04d}.txt"
        f.write_text("x", encoding="utf-8")
        os.utime(f, (now - 1000 + i, now - 1000 + i))
    removed = prune_outputs_cache(tmp_path)
    left = sorted(p.name for p in tmp_path.glob("*.txt"))
    assert removed == 20
    assert len(left) == 500
    assert left[0] == "t_0020.txt" and left[-1] == "t_0519.txt"


def test_prune_no_toca_lo_que_no_es_txt_ni_falla_sin_carpeta(tmp_path):
    (tmp_path / "otra.json").write_text("{}", encoding="utf-8")
    assert prune_outputs_cache(tmp_path) == 0
    assert (tmp_path / "otra.json").exists()
    assert prune_outputs_cache(tmp_path / "no-existe") == 0
