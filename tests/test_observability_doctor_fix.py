from __future__ import annotations

import shutil
import time
from pathlib import Path

from harness.context.memory import MemoryFact, MemoryStore
from harness.execution.paths import HarnessPaths
from harness.governance.policy import DecisionStore, compile_policy
from harness.lifecycle.multisession import MultisesionStore
from harness.observability.doctor import _declared_extra_checks, find_real_duplicates, fix_doctor, run_doctor, select_checks


def _clone_full_repo(tmp_path: Path, overlay_root: Path | None = None) -> HarnessPaths:
    src = Path(__file__).resolve().parents[1]
    dst = tmp_path / "repo"
    shutil.copytree(src / "harness", dst / "harness", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(src / "docs", dst / "docs")
    shutil.copytree(src / "adapters", dst / "adapters")
    shutil.copytree(src / "policy", dst / "policy")
    shutil.copytree(src / "skills", dst / "skills")  # harness/tools/SPEC.md cita skills/manifest.json
    # harness/observability/SPEC.md cites knowledge/, benchmarks/fp_bank/ and tests/: without them the clone
    # reports broken doc refs that the real repo does not have.
    for name in ("knowledge", "benchmarks", "tests"):
        shutil.copytree(src / name, dst / name, ignore=shutil.ignore_patterns("__pycache__"))
    (dst / "AGENTS.md").write_text((src / "AGENTS.md").read_text(encoding="utf-8"), encoding="utf-8")
    return HarnessPaths(
        code_root=dst,
        state_root=tmp_path / "state",
        memory_root=tmp_path / "memory",
        data_root=tmp_path / "data",
        overlay_root=overlay_root,
    )


def test_doctor_fix_repairs_mechanical_drift_but_blocks_semantic_conflict(
    tmp_path: Path, seed_mirror, seed_compiled, live_overlay
) -> None:
    paths = _clone_full_repo(tmp_path, live_overlay)  # la política del dueño vive en su capa (Fase 2)
    seed_mirror(paths.code_root, paths.data_root)
    seed_compiled(paths.compiled_dir(), paths.code_root)
    # 1. Crear lock expirado, drift manual en el AGENTS.md compilado e índice sin reconstruir
    ms = MultisesionStore(paths.state_root)
    ms.acquire_lock("gpu", "s-dead", scope="global", ttl_seconds=5.0, now=100.0)
    paths.agents_md_out().write_text("# drift manual\n", encoding="utf-8")
    mem = MemoryStore(paths.memory_root / "facts")
    mem.save(MemoryFact(id="f1", title="Vivo", domain="demo", body="ok"))

    broken = run_doctor(paths)
    # Tarea 13 (C8): los del núcleo más los opcionales que declara la capa del dueño.
    assert broken.ok is False
    assert [c.name for c in broken.checks] == [s.name for s in select_checks(_declared_extra_checks(paths))]

    # Sin los chequeos que leen la máquina (C8, `--ci`): el clon de `tmp_path` no es el código desplegado en el home
    # real, así que sus hooks rellenados (`{code_root}` = el clon) nunca coinciden con los desplegados (Tarea 12).
    fixed = fix_doctor(paths, ci=True)
    assert fixed.doctor_ok is True
    assert not fixed.blocked
    assert any("Recompiled" in a for a in fixed.actions)
    assert any("expired locks" in a for a in fixed.actions)
    assert not list((paths.state_root / "multisession" / "locks").glob("*.json"))

    # 2. Conflict between decisions en el ledger de la capa más alta NO se repara y queda ROJO
    import json

    dec_path = paths.decision_layers()[-1][1]
    raw = json.loads(dec_path.read_text(encoding="utf-8"))
    dup = dict(raw[1])
    dup["id"] = "DEC-DUP"
    dup["status"] = "active"
    raw.append(dup)
    dec_path.write_text(json.dumps(raw, indent=2), encoding="utf-8")

    conflict_rep = fix_doctor(paths)
    assert conflict_rep.doctor_ok is False
    assert any("Conflict between decisions" in b for b in conflict_rep.blocked)


def test_find_real_duplicates_catches_copied_py_inside_harness(tmp_path: Path) -> None:
    paths = _clone_full_repo(tmp_path)
    orig = paths.code_root / "harness" / "execution" / "checkpoint.py"
    copy = paths.code_root / "harness" / "execution" / "checkpoint_copy.py"
    copy.write_bytes(orig.read_bytes())

    dups = find_real_duplicates(paths.code_root)
    assert len(dups) >= 1
    rep = run_doctor(paths)
    assert rep.ok is False
    by_name = {c.name: c for c in rep.checks}
    assert by_name["clean_boundaries"].ok is False
