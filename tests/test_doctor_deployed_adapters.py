"""Cambio 9 de la investigación memoria-conectada: el doctor compara lo desplegado con su canónico.

`harness deploy --dry-run` ya comparaba hashes, pero solo si alguien lo corría; ahora es una compuerta.
"""

from __future__ import annotations

import json
from pathlib import Path

from harness.observability.doctor import _check_deployed_adapters_hash


def _repo(tmp_path: Path) -> tuple[Path, Path]:
    adapters = tmp_path / "repo" / "adapters"
    (adapters / "drivers").mkdir(parents=True)
    (adapters / "AGENTS.md").write_bytes(b"regla\r\n")
    (adapters / "manifest.json").write_text(
        json.dumps([{"name": "AGENTS.md", "source": "AGENTS.md", "destination_rel_home": "AGENTS.md"}]),
        encoding="utf-8",
    )
    home = tmp_path / "home"
    home.mkdir()
    return adapters, home


def test_in_sync_is_green_even_with_other_line_endings(tmp_path: Path) -> None:
    adapters, home = _repo(tmp_path)
    (home / "AGENTS.md").write_bytes(b"regla\n")
    res = _check_deployed_adapters_hash(adapters, home)
    assert res.ok, res.detail


def test_drifted_copy_is_red_and_names_it(tmp_path: Path) -> None:
    adapters, home = _repo(tmp_path)
    (home / "AGENTS.md").write_bytes(b"editada a mano\n")
    res = _check_deployed_adapters_hash(adapters, home)
    assert not res.ok
    assert "AGENTS.md" in res.detail and "drifted" in res.detail


def test_missing_deployed_copy_is_red(tmp_path: Path) -> None:
    adapters, home = _repo(tmp_path)
    res = _check_deployed_adapters_hash(adapters, home)
    assert not res.ok
    assert "missing_target" in res.detail


def test_run_doctor_includes_the_check() -> None:
    import inspect

    from harness.observability import doctor

    # Tarea 13 (C8): `run_doctor` corre el registro; el chequeo es del núcleo (no opcional) y lee la máquina.
    spec = doctor.CHECKS["deployed_adapters_hash"]
    assert not spec.optional and spec.machine
    assert "deployed_adapters_hash" in {s.name for s in doctor.select_checks()}
    assert "_check_deployed_adapters_hash(" in inspect.getsource(spec.run)
