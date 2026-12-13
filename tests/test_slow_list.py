"""`tests/slow_tests.txt` no caduca en silencio: cada entrada apunta a un fichero y una prueba que existen."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIST = Path(__file__).with_name("slow_tests.txt")


def test_cada_prueba_lenta_listada_existe():
    entries = [ln.strip() for ln in LIST.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
    assert entries, "la lista de pruebas lentas está vacía"
    missing = []
    for nodeid in entries:
        file_part, *rest = nodeid.split("::")
        func = re.sub(r"\[.*\]$", "", rest[-1])
        path = ROOT / file_part
        if not path.is_file() or not re.search(rf"^\s*def {re.escape(func)}\(", path.read_text(encoding="utf-8"), re.M):
            missing.append(nodeid)
    assert not missing, f"entradas sin prueba (regenera con tests/slow_tests.py): {missing}"
