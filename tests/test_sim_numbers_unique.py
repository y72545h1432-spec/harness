"""Un número SIM es de una sola pieza: ni dos guardas ni dos fichas lo comparten.

Dos ramas que crecen a la vez toman el mismo «siguiente libre», y `sim_cards.load_cards` se queda con la última línea
sin avisar. Se lee el código con `ast`, no una lista de constantes: una pieza nueva entra sola."""
from __future__ import annotations

import ast
import json
from pathlib import Path

from harness.execution.paths import resolve_paths
from harness.verification import sim_cards

ROOT = Path(__file__).resolve().parents[1]


def _literal_kwargs(call: ast.Call) -> dict[str, str]:
    return {k.arg: k.value.value for k in call.keywords
            if k.arg and isinstance(k.value, ast.Constant) and isinstance(k.value.value, str)}


def _claims_in_code(package: Path) -> list[tuple[str, str, str]]:
    """`(número, pieza, dónde)` de cada `SimEntry(id=, component=)` y cada `GuardSpec(id=, sim_id=)` del paquete."""
    out = []
    for py in sorted(package.rglob("*.py")):
        for node in ast.walk(ast.parse(py.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            kw = _literal_kwargs(node)
            where = f"{py.relative_to(package).as_posix()}:{node.lineno}"
            if name == "SimEntry" and {"id", "component"} <= kw.keys():
                out.append((kw["id"], kw["component"], where))
            elif name == "GuardSpec" and {"id", "sim_id"} <= kw.keys():
                out.append((kw["sim_id"], kw["id"], where))
    return out


def _claims_in_cards(path: Path) -> list[tuple[str, str, str]]:
    if not path.is_file():
        return []
    lines = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return [(c["id"], c["component"], f"{path.name}:{n}") for n, c in enumerate(lines, start=1)]


def _shared(claims: list[tuple[str, str, str]]) -> dict[str, list[str]]:
    by_id: dict[str, dict[str, str]] = {}
    for sim_id, piece, where in claims:
        by_id.setdefault(sim_id, {}).setdefault(piece, where)
    return {i: [f"{p} ({w})" for p, w in pieces.items()] for i, pieces in by_id.items() if len(pieces) > 1}


def test_two_pieces_with_the_same_number_are_reported(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text('E = SimEntry(id="SIM-900", component="uno")\n', encoding="utf-8")
    (tmp_path / "b.py").write_text('G = GuardSpec(id="dos", sim_id="SIM-900")\n', encoding="utf-8")
    assert _shared(_claims_in_code(tmp_path)) == {"SIM-900": ["uno (a.py:1)", "dos (b.py:1)"]}


def test_no_sim_number_is_shared() -> None:
    paths = resolve_paths(ROOT)
    claims = _claims_in_code(ROOT / "harness") + _claims_in_cards(sim_cards.core_cards_path(ROOT))
    if paths.overlay_root is not None:
        claims += _claims_in_code(paths.overlay_root / "plugins")
        claims += _claims_in_cards(sim_cards.layer_cards_path(paths.overlay_root))
    assert len({i for i, _, _ in claims}) > 20  # si el barrido se queda vacío, la prueba no dice nada
    assert _shared(claims) == {}


def test_each_card_file_has_one_line_per_number() -> None:
    paths = resolve_paths(ROOT)
    files = [sim_cards.core_cards_path(ROOT)]
    if paths.overlay_root is not None:
        files.append(sim_cards.layer_cards_path(paths.overlay_root))
    for f in files:
        ids = [i for i, _, _ in _claims_in_cards(f)]
        assert len(ids) == len(set(ids)), f.name
