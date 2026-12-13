"""T7 de la Ola 4.3: los registros se comprimen sin perder una línea y nunca se borran por viejos."""
from __future__ import annotations

import gzip
from datetime import datetime, timezone
from pathlib import Path

from harness.observability.doctor import check_disk_free
from harness.observability.log_archive import ROTATING, archive_logs

NOW = datetime(2026, 12, 4, 20, 0, 0, tzinfo=timezone.utc)


def _write(p: Path, n: int) -> bytes:
    data = "".join(f'{{"i":{i},"x":"{"a" * 40}"}}\n' for i in range(n)).encode()
    p.write_bytes(data)
    return data


def test_archiva_sin_perder_lineas_y_el_vivo_vuelve_a_empezar(tmp_path):
    logs, arch = tmp_path / "logs", tmp_path / "arch"
    logs.mkdir()
    data = _write(logs / "guard_decisions.jsonl", 2000)
    res = archive_logs(logs, arch, max_bytes=1000, now=NOW)
    assert [r.action for r in res if r.name == "guard_decisions"] == ["archived"]
    (gz,) = (arch / "guard_decisions").glob("*.jsonl.gz")
    assert gzip.decompress(gz.read_bytes()) == data
    assert not (logs / "guard_decisions.jsonl").exists() and not list(logs.glob(f"*{ROTATING}"))
    with open(logs / "guard_decisions.jsonl", "a", encoding="utf-8") as fh:  # el próximo hook escribe en uno nuevo
        fh.write('{"i":"nuevo"}\n')
    assert (logs / "guard_decisions.jsonl").read_text(encoding="utf-8") == '{"i":"nuevo"}\n'


def test_bajo_el_tope_no_se_toca(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    data = _write(logs / "events.jsonl", 5)
    res = archive_logs(logs, tmp_path / "arch", max_bytes=10**9, now=NOW)
    assert {r.action for r in res} == {"skipped"}
    assert (logs / "events.jsonl").read_bytes() == data


def test_una_corrida_cortada_a_mitad_se_termina_en_la_siguiente(tmp_path):
    logs, arch = tmp_path / "logs", tmp_path / "arch"
    logs.mkdir()
    data = _write(logs / f"events.20261201T000000000000Z{ROTATING}", 50)
    res = archive_logs(logs, arch, max_bytes=10**9, now=NOW)
    assert "archived" in [r.action for r in res]
    (gz,) = (arch / "events").glob("*.jsonl.gz")
    assert gzip.decompress(gz.read_bytes()) == data and not list(logs.glob(f"*{ROTATING}"))


def test_disco_libre_avisa_bajo_10_y_rojo_bajo_5(tmp_path):
    gb = 1024**3
    assert check_disk_free(tmp_path, free_bytes=17 * gb).ok and not check_disk_free(tmp_path, free_bytes=17 * gb).warn
    warn = check_disk_free(tmp_path, free_bytes=8 * gb)
    assert warn.ok and warn.warn
    assert not check_disk_free(tmp_path, free_bytes=4 * gb).ok


def test_leer_decisiones_incluye_las_archivadas(tmp_path):
    from harness.governance import decision_log

    state, arch = tmp_path / "state", tmp_path / "arch"
    (state / "logs").mkdir(parents=True)
    decision_log.decisions_path(state).write_text('{"decision_id":"viejo"}\n', encoding="utf-8")
    archive_logs(state / "logs", arch, max_bytes=1, now=NOW)
    decision_log.decisions_path(state).write_text('{"decision_id":"nuevo"}\n', encoding="utf-8")
    ids = [r["decision_id"] for r in decision_log.read_rows(state, arch / "guard_decisions")]
    assert ids == ["viejo", "nuevo"]
