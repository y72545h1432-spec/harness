"""`harness report verify <informe.json>`: cada cifra del informe lleva a su artefacto (verificador determinista).

Reglas, por cada cifra de cada semana (`weeks[].figures`):
- `value` no nulo exige `formula` y `source` no vacíos y `n` entero;
- `value: null` exige `why` no vacío (un hueco sin explicación no vale);
- cada ruta que aparezca en `source` (empieza por `~`, una unidad `C:`, `%VAR%` o `docs/`) debe existir; si lleva
  comodín (`*`, `?`, o el marcador `AAAA-MM-DD`) tiene que casar al menos un fichero o carpeta.
Las rutas relativas `docs/...` se resuelven contra la raíz del código. Una fuente sin ninguna ruta reconocible
(p. ej. «git log en: ...» lleva rutas de repos; texto libre no) solo se exige no vacía. Sale ≠ 0 si algo falla.

Recálculo (A3): una cifra con `value` puede declarar `recompute`, la receta mecánica de su valor:
``{"file": ruta, "agg": count|sum|mean|min|max|p<0-100>, "field": campo, "where": {campo: valor}, "tolerance": 0.01}``
sobre un `.jsonl` (una fila JSON por línea). El verificador relee el fichero, recalcula y falla si
`|value - recalculado| > tolerance` (tolerancia explícita; 0.01 si no se declara) o si `n` no es el número de
filas usadas. Una receta rota (fichero ausente, agregado desconocido, sin filas) es un fallo, nunca un verde.
Las cifras sin `recompute` NO se dan por verificadas: salen como «no recalculables» (`verify_report_detail`)."""

from __future__ import annotations

import glob
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from harness.observability.report_weekly import pct

DEFAULT_TOLERANCE = 0.01

_PATH_RE = re.compile(r"(?:(?:~|[A-Za-z]:|%[A-Za-z_]+%)[\\/]|(?<![\w*/\\.])docs/)[^\s;,()]*")
_PERCENTILE_RE = re.compile(r"p(\d{1,3}(?:\.\d+)?)")


def source_paths(source: str) -> list[str]:
    out = []
    for m in _PATH_RE.finditer(source or ""):
        out.append(m.group(0).rstrip(".:"))
    return out


def _exists(raw: str, code_root: Path) -> bool:
    p = raw.replace("YYYY-MM-DD", "*").replace("AAAA-MM-DD", "*")  # `AAAA`, en los informes guardados antes del inglés
    p = os.path.expandvars(os.path.expanduser(p))
    if not os.path.isabs(p):
        p = str(code_root / p)
    if any(c in p for c in "*?["):
        return bool(glob.glob(p, recursive=True))
    return os.path.exists(p)


def _rows(spec: dict[str, Any], code_root: Path) -> list[dict[str, Any]]:
    raw = str(spec.get("file") or "")
    if not raw:
        raise ValueError("`recompute` has no `file`")
    p = os.path.expandvars(os.path.expanduser(raw))
    path = Path(p) if os.path.isabs(p) else code_root / p
    if not path.is_file():
        raise ValueError(f"the file of `recompute` does not exist: {raw}")
    rows = []
    for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not ln.strip():
            continue
        try:
            o = json.loads(ln)
        except ValueError:
            continue
        if isinstance(o, dict):
            rows.append(o)
    where = spec.get("where") or {}
    return [r for r in rows if all(r.get(k) == v for k, v in where.items())]


def recompute_value(spec: dict[str, Any], code_root: Path) -> tuple[float, int]:
    """(valor recalculado, filas usadas). Lanza ValueError si la receta no se puede ejecutar."""
    agg = str(spec.get("agg") or "")
    m = _PERCENTILE_RE.fullmatch(agg)
    if agg not in ("count", "sum", "mean", "min", "max") and not m:
        raise ValueError(f"unknown aggregate in `recompute`: {agg!r}")
    rows = _rows(spec, code_root)
    if agg == "count":
        return float(len(rows)), len(rows)
    field_name = spec.get("field")
    if not field_name:
        raise ValueError("`recompute` has no `field`")
    vals = [float(r[field_name]) for r in rows
            if isinstance(r.get(field_name), (int, float)) and not isinstance(r.get(field_name), bool)]
    if not vals:
        raise ValueError("`recompute` has no row with that numeric field")
    if m:
        q = float(m.group(1))
        if q > 100:
            raise ValueError(f"percentile outside 0-100: {agg}")
        return float(pct(vals, q)), len(vals)
    out = {"sum": sum(vals), "mean": sum(vals) / len(vals), "min": min(vals), "max": max(vals)}[agg]
    return float(out), len(vals)


@dataclass
class VerifyResult:
    fails: list[str] = field(default_factory=list)
    checked: int = 0
    recalculated: list[str] = field(default_factory=list)
    not_recalculable: list[str] = field(default_factory=list)


def verify_report(report: dict[str, Any], *, code_root: Path) -> tuple[list[str], int]:
    """(fallos nombrados, cifras revisadas)."""
    d = verify_report_detail(report, code_root=code_root)
    return d.fails, d.checked


def verify_report_detail(report: dict[str, Any], *, code_root: Path) -> VerifyResult:
    res = VerifyResult()
    fails = res.fails
    weeks = report.get("weeks")
    if not isinstance(weeks, list):
        fails.append("the report has no `weeks` list")
        return res
    for w in weeks:
        label = w.get("week", "?")
        for name, f in (w.get("figures") or {}).items():
            res.checked += 1
            tag = f"{label}/{name}"
            if not isinstance(f, dict) or "value" not in f:
                fails.append(f"{tag}: the figure has no `value`")
                continue
            if f["value"] is None:
                if not str(f.get("why") or "").strip():
                    fails.append(f"{tag}: value is null and there is no `why`")
                continue
            missing = [k for k in ("formula", "source") if not str(f.get(k) or "").strip()]
            if missing:
                fails.append(f"{tag}: it has no " + " or ".join(f"`{k}`" for k in missing))
            n = f.get("n")
            if isinstance(n, bool) or not isinstance(n, int):
                fails.append(f"{tag}: `n` is missing or is not an integer")
            for raw in source_paths(str(f.get("source") or "")):
                if not _exists(raw, code_root):
                    fails.append(f"{tag}: the source does not exist or matches no file: {raw}")
            spec = f.get("recompute")
            if spec is None:
                res.not_recalculable.append(tag)
                continue
            _recheck(tag, f, spec, code_root, res)
    return res


def _recheck(tag: str, f: dict[str, Any], spec: Any, code_root: Path, res: VerifyResult) -> None:
    value = f["value"]
    if not isinstance(spec, dict) or isinstance(value, bool) or not isinstance(value, (int, float)):
        res.fails.append(f"{tag}: `recompute` is malformed or `value` is not a number")
        return
    try:
        tol = float(spec.get("tolerance", DEFAULT_TOLERANCE))
        got, used = recompute_value(spec, code_root)
    except (ValueError, TypeError, OSError) as exc:
        res.fails.append(f"{tag}: could not be recomputed: {exc}")
        return
    if tol < 0:
        res.fails.append(f"{tag}: `tolerance` is negative")
        return
    res.recalculated.append(tag)
    if abs(float(value) - got) > tol:
        res.fails.append(f"{tag}: value {value} does not match the recomputed {round(got, 6)} (tolerance {tol})")
    n = f.get("n")
    if isinstance(n, int) and not isinstance(n, bool) and n != used:
        res.fails.append(f"{tag}: `n` {n} does not match the {used} rows used")
