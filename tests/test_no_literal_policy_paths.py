"""Una sola fuente de rutas (C2): nada en el paquete fija a mano lo compilado, el ledger ni `adapters/`.

Las rutas salen de `HarnessPaths` (`decision_layers()`, `compiled_dir()`, `agents_md_out()`, `adapter_dirs()`).
Excepciones: `harness/execution/paths.py` (las define) y `harness/_hook_entry.py` (solo biblioteca estándar a
propósito; su camino de fallo lee solo los drivers del núcleo).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "harness"
EXEMPT = {
    PACKAGE / "execution" / "paths.py",
    PACKAGE / "_hook_entry.py",
}

# `\\{1,2}`: también la forma escapada de Windows, `"policy\\compiled"` en el código fuente.
POLICY_RE = re.compile(r"""policy["']?\s*(?:[/,]|\\{1,2})\s*["']?(compiled|decisions\.json)""")
ADAPTERS_RE = re.compile(r"""["']adapters(["']|/|\\{1,2})""")


def _offending_lines(text: str) -> list[tuple[int, str]]:
    hits: list[tuple[int, str]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if POLICY_RE.search(line) or ADAPTERS_RE.search(line):
            hits.append((lineno, line.strip()))
    return hits


@pytest.mark.parametrize(
    "snippet",
    [
        'root / "policy" / "compiled"',
        "root / 'policy' / 'decisions.json'",
        '"policy/compiled"',
        r'r"policy\compiled"',
        r'"policy\\compiled"',
        r'"adapters\\drivers"',
        'Path("policy", "compiled")',
        'Path("policy", "decisions.json")',
        'root / "adapters" / "AGENTS.md"',
        '"adapters/drivers"',
        "'adapters'",
    ],
)
def test_expressions_match_known_literal_shapes(snippet: str) -> None:
    assert _offending_lines(snippet), snippet


@pytest.mark.parametrize(
    "snippet",
    [
        "paths.compiled_dir()",
        "paths.agents_md_out()",
        "paths.adapter_dirs()[0]",
        'layer_path = dict(paths.decision_layers())["base"]',
        "# la política compilada vive fuera del árbol",
    ],
)
def test_expressions_do_not_match_harnesspaths_calls(snippet: str) -> None:
    assert not _offending_lines(snippet), snippet


def test_package_has_no_literal_policy_or_adapter_paths() -> None:
    offenders: list[str] = []
    for py in sorted(PACKAGE.rglob("*.py")):
        if py in EXEMPT:
            continue
        text = py.read_text(encoding="utf-8")
        for lineno, line in _offending_lines(text):
            offenders.append(f"{py.relative_to(ROOT).as_posix()}:{lineno}: {line}")
    assert not offenders, (
        f"{len(offenders)} ruta(s) fija(s) a lo compilado, al ledger o a adapters/; usa HarnessPaths:\n"
        + "\n".join(offenders)
    )
