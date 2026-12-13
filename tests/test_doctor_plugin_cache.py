"""Pieza 4 del triaje: check `plugin_cache` del doctor (solo mide; sustituye a la rutina LimpiarTempPlugins)."""

from __future__ import annotations

import os
import time
from pathlib import Path

from harness.observability.doctor import _check_plugin_cache


def _dir(root: Path, name: str, age_h: float, size: int = 100) -> Path:
    d = root / name
    d.mkdir(parents=True)
    (d / "f.bin").write_bytes(b"x" * size)
    t = time.time() - age_h * 3600
    os.utime(d, (t, t))
    return d


def test_cache_ausente_o_vacia_en_verde(tmp_path):
    assert _check_plugin_cache(tmp_path / "no_existe").ok
    (tmp_path / "c").mkdir()
    assert _check_plugin_cache(tmp_path / "c").ok


def test_temp_git_viejo_en_rojo_y_dice_cual(tmp_path):
    _dir(tmp_path, "temp_git_viejo", 30, size=2048)
    _dir(tmp_path, "temp_git_nuevo", 1)
    _dir(tmp_path, "plugin_normal", 500)  # carpeta vieja que no es temp_git_*: no cuenta
    r = _check_plugin_cache(tmp_path)
    assert not r.ok and r.name == "plugin_cache"
    assert "temp_git_viejo" in r.detail and "temp_git_nuevo" not in r.detail and "plugin_normal" not in r.detail
    assert "2048" in r.detail or "KB" in r.detail


def test_temp_git_reciente_en_verde(tmp_path):
    _dir(tmp_path, "temp_git_nuevo", 23)
    assert _check_plugin_cache(tmp_path).ok


def test_tamano_sobre_el_limite_en_rojo(tmp_path):
    _dir(tmp_path, "plugin_a", 1, size=5000)
    assert _check_plugin_cache(tmp_path, max_bytes=10_000).ok
    r = _check_plugin_cache(tmp_path, max_bytes=1_000)
    assert not r.ok and "tama" in r.detail.lower()


def test_solo_mide_no_borra(tmp_path):
    d = _dir(tmp_path, "temp_git_viejo", 99)
    _check_plugin_cache(tmp_path)
    assert d.is_dir() and (d / "f.bin").is_file()
