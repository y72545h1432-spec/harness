"""A3 · `report verify` recalcula cada cifra que declara cómo se obtiene (`recompute`) y falla si no coincide."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from harness.observability.report_verify import verify_report, verify_report_detail


def _rep(figs):
    return {"weeks": [{"week": "2026-W48", "figures": figs}]}


def _ok(src):
    return {"value": 3, "formula": "cuenta", "source": src, "n": 3}


def _jsonl(tmp_path, vals):
    p = tmp_path / "m.jsonl"
    p.write_text("\n".join(json.dumps({"tokens": v, "kind": "a" if v else "b"}) for v in vals), encoding="utf-8")
    return p


def _rec(p, value, **rc):
    rc = {"file": str(p), "field": "tokens", "agg": "sum", **rc}
    return {"value": value, "formula": "suma de tokens", "source": str(p), "n": 3, "recompute": rc}


def test_cifra_falseada_no_pasa_aunque_la_estructura_sea_valida(tmp_path):
    """El caso real: value 1.0 en lugar de 175933.6, con fuente y fórmula en orden. Antes: rc 0."""
    p = _jsonl(tmp_path, [100000.0, 50000.0, 25933.6])
    fails, _ = verify_report(_rep({"ok": _rec(p, 175933.6), "falsa": _rec(p, 1.0)}), code_root=tmp_path)
    assert len(fails) == 1 and "falsa" in fails[0] and "175933.6" in fails[0] and "1.0" in fails[0]


def test_tolerancia_explicita_en_los_decimales(tmp_path):
    p = _jsonl(tmp_path, [1.0, 2.0, 3.0])
    figs = {"ok": _rec(p, 6.004, tolerance=0.01), "mal": _rec(p, 6.02, tolerance=0.01),
            "d": _rec(p, 6.5)}  # la tolerancia por defecto es 0.01
    fails, _ = verify_report(_rep(figs), code_root=tmp_path)
    assert sorted(f.split(":")[0].split("/")[1] for f in fails) == ["d", "mal"]


def test_agregados_where_y_n(tmp_path):
    p = _jsonl(tmp_path, [10.0, 20.0, 0])
    figs = {
        "media": _rec(p, 10.0, agg="mean"),
        "cuenta": _rec(p, 3, agg="count"),
        "filtrado": {**_rec(p, 30.0, where={"kind": "a"}), "n": 2},
        "p90": _rec(p, 18.0, agg="p90"),
        "n_mal": _rec(p, 30.0, where={"kind": "a"}),  # n=3 pero casan 2 filas
    }
    fails, _ = verify_report(_rep(figs), code_root=tmp_path)
    assert len(fails) == 1 and "n_mal" in fails[0] and "`n`" in fails[0]


def test_recompute_roto_es_un_fallo_no_un_verde(tmp_path):
    figs = {"sin_fichero": _rec(tmp_path / "no.jsonl", 1.0),
            "agg_raro": _rec(_jsonl(tmp_path, [1.0]), 1.0, agg="mediana")}
    fails, _ = verify_report(_rep(figs), code_root=tmp_path)
    assert sum("could not be recomputed" in f for f in fails) == 2


def test_las_cifras_sin_recompute_se_marcan_no_recalculables(tmp_path):
    p = _jsonl(tmp_path, [1.0, 2.0, 3.0])
    rep = _rep({"r": _rec(p, 6.0), "libre": _ok(str(p)), "hueco": {"value": None, "why": "nada", "n": 0}})
    d = verify_report_detail(rep, code_root=tmp_path)
    assert d.fails == [] and d.checked == 3
    assert d.recalculated == ["2026-W48/r"]
    assert d.not_recalculable == ["2026-W48/libre"]  # el hueco explicado no es una cifra que recalcular


def test_cli_dice_no_recalculable_y_sale_1_si_una_cifra_es_falsa(tmp_path):
    p = _jsonl(tmp_path, [1.0, 2.0, 3.0])
    out = tmp_path / "i.json"
    cmd = [sys.executable, "-X", "utf8", "-m", "harness", "report", "verify", str(out)]
    cwd = Path(__file__).resolve().parents[1]
    out.write_text(json.dumps(_rep({"r": _rec(p, 6.0), "libre": _ok(str(p))})), encoding="utf-8")
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", cwd=cwd)
    assert r.returncode == 0 and "NOT RECOMPUTABLE" in r.stdout and "libre" in r.stdout
    assert "1 recomputed" in r.stdout
    out.write_text(json.dumps(_rep({"r": _rec(p, 1.0)})), encoding="utf-8")
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", cwd=cwd)
    assert r.returncode == 1 and "FAIL" in r.stdout
