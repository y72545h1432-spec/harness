"""Regenera `tests/slow_tests.txt` desde un junit de la suite en SERIE: las pruebas que tardan >= 1 s.

Uso: py -X utf8 -m pytest -p no:cacheprovider --junitxml=serie.xml
     py -X utf8 tests/slow_tests.py serie.xml
El conftest marca `slow` a las de la lista; el día a día corre `pytest -m "not slow" -n 4` y el cierre de lote la
suite entera. Mídelo sin otra carga en la máquina: bajo carga todo parece lento.
"""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

THRESHOLD_S = 1.0
TESTS = Path(__file__).resolve().parent
OUT = TESTS / "slow_tests.txt"


def nodeid(classname: str, name: str) -> str:
    parts = classname.split(".")
    for i in range(len(parts), 0, -1):  # tests.test_x.TestClase -> tests/test_x.py::TestClase
        if (TESTS.parent / Path(*parts[:i])).with_suffix(".py").is_file():
            return "::".join(["/".join(parts[:i]) + ".py", *parts[i:], name])
    raise SystemExit(f"no encuentro el fichero de {classname}")


def main(junit: str) -> None:
    rows = []
    for tc in ET.parse(junit).getroot().iter("testcase"):
        if float(tc.get("time") or 0) >= THRESHOLD_S:
            rows.append(nodeid(tc.get("classname"), tc.get("name")))
    header = (f"# Pruebas >= {THRESHOLD_S:g} s en serie (regenerar con tests/slow_tests.py). "
              f"{len(rows)} pruebas.\n")
    OUT.write_text(header + "".join(f"{r}\n" for r in sorted(set(rows))), encoding="utf-8")
    print(f"{OUT}: {len(set(rows))} pruebas lentas")


if __name__ == "__main__":
    main(sys.argv[1])
