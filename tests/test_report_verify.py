"""Pieza 3 del triaje: `harness report verify`, cada cifra lleva a su artefacto."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from harness.observability.report_verify import source_paths, verify_report


def _rep(figs):
    return {"weeks": [{"week": "2026-W48", "figures": figs}]}


def _ok(src):
    return {"value": 3, "formula": "cuenta", "source": src, "n": 3}


def test_dos_fallos_nombrados(tmp_path):
    real = tmp_path / "datos.jsonl"
    real.write_text("{}", encoding="utf-8")
    rep = _rep({
        "buena": _ok(f"{real} (algo)"),
        "sin_fuente": {"value": 1, "formula": "f", "n": 1},
        "fuente_inexistente": _ok(str(tmp_path / "no_esta.jsonl")),
        "hueco_explicado": {"value": None, "why": "sin datos", "n": 0},
    })
    fails, n = verify_report(rep, code_root=tmp_path)
    assert n == 4 and len(fails) == 2
    assert any("sin_fuente" in f and "source" in f for f in fails)
    assert any("fuente_inexistente" in f and "no_esta.jsonl" in f for f in fails)


def test_null_sin_why_y_n_ausente(tmp_path):
    fails, _ = verify_report(_rep({"a": {"value": None, "n": 0},
                                   "b": {"value": 1, "formula": "f", "source": "texto libre"}}), code_root=tmp_path)
    assert len(fails) == 2 and "why" in fails[0] and "`n`" in fails[1]


def test_comodin_debe_casar_algo(tmp_path):
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "2026-11-25.json").write_text("{}", encoding="utf-8")
    ok = _ok(f"{tmp_path.as_posix()}/d/AAAA-MM-DD.json (x)")
    mal = _ok(f"{tmp_path.as_posix()}/d/*.csv")
    fails, _ = verify_report(_rep({"ok": ok, "mal": mal}), code_root=tmp_path)
    assert len(fails) == 1 and "mal" in fails[0]


def test_extrae_rutas_de_texto_con_varias():
    s = "git log en: C:\\a\\b, D:\\c; ~/.claude/projects/*/*.jsonl y */subagents/*.jsonl (x); precios: docs/r/M07.md filas"
    assert source_paths(s) == ["C:\\a\\b", "D:\\c", "~/.claude/projects/*/*.jsonl", "docs/r/M07.md"]


def test_cli_sale_distinto_de_cero(tmp_path):
    p = tmp_path / "i.json"
    p.write_text(json.dumps(_rep({"x": {"value": 1, "formula": "f", "n": 1}})), encoding="utf-8")
    r = subprocess.run([sys.executable, "-X", "utf8", "-m", "harness", "report", "verify", str(p)],
                       capture_output=True, text=True, encoding="utf-8", cwd=Path(__file__).resolve().parents[1])
    assert r.returncode != 0 and "x" in r.stdout
    p.write_text(json.dumps(_rep({"x": {"value": None, "why": "nada", "n": 0}})), encoding="utf-8")
    r = subprocess.run([sys.executable, "-X", "utf8", "-m", "harness", "report", "verify", str(p)],
                       capture_output=True, text=True, encoding="utf-8", cwd=Path(__file__).resolve().parents[1])
    assert r.returncode == 0
