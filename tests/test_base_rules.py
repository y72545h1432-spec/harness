"""Reglas de la base (Tarea 14, Q5, C3, C12): el ledger del núcleo en inglés, ids `BASE-`, marca de perfil.

Sin capa, la base sola tiene que compilar y verificar en VERDE en los dos perfiles, con un `AGENTS.md` en inglés
dentro del presupuesto. Todo en `tmp_path`: nunca se compila contra el estado real."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from harness.execution.paths import HarnessPaths
from harness.governance.policy import MAX_COMPILED_AGENTS_BYTES, compile_policy, verify_policy

REPO = Path(__file__).resolve().parents[1]
LEDGER = REPO / "policy" / "decisions.json"
BOTH = ["general", "projects"]
# Lo que es del dueño no entra en la base (Q5): sus proyectos, su buzón, su calendario y sus datos.
OWNER_WORDS = re.compile(
    r"buz[oó]n|s[aá]bado|saturday|harness-private|harness-data|ecosystem|ecosistema|automatizar"
    r"|due[nñ]o|owner|R0\d\d|DEC-\d",
    re.IGNORECASE,
)
# Las reglas que imponen trabajo en equipo van solo a `projects` (C12).
TEAM_TOPICS = {"rule.17", "rule.30", "rule.unfold_and_sim"}
# Las pocas reglas cortas de `general` (Q15): evidencia, simplificar, no adivinar; y las que protegen.
GENERAL_TOPICS = {"rule.02", "rule.27", "rule.research_memory_pointer", "rule.23", "rule.25", "rule.31",
                  "perm.write_scope"}


def _rows() -> list[dict]:
    return json.loads(LEDGER.read_text(encoding="utf-8"))


def _paths(tmp_path: Path, profile: str) -> HarnessPaths:
    code = tmp_path / "code"
    (code / "policy").mkdir(parents=True)
    shutil.copy2(LEDGER, code / "policy" / "decisions.json")
    return HarnessPaths(
        code_root=code,
        state_root=tmp_path / "state",
        memory_root=tmp_path / "memory",
        data_root=tmp_path / "data",
        overlay_root=None,
        profile=profile,
    )


def test_base_ledger_ids_profiles_and_no_owner_data() -> None:
    rows = _rows()
    assert rows, "la base no puede nacer vacía (Tarea 14)"
    assert [r["id"] for r in rows] == [f"BASE-{i:03d}" for i in range(1, len(rows) + 1)]
    for r in rows:
        assert r["status"] == "active", r["id"]
        assert r["spec"].get("profiles") in (BOTH, ["projects"]), r["id"]
        text = json.dumps({k: r[k] for k in ("title", "spec", "reason", "source")}, ensure_ascii=False)
        assert not OWNER_WORDS.search(text), f"{r['id']}: {OWNER_WORDS.search(text).group(0)!r}"
        assert "«" not in text and "»" not in text, f"{r['id']}: sin citas"
        assert re.fullmatch(r"[\x20-\x7e]*", text), f"{r['id']}: la base va en inglés (ASCII)"
        assert r["reason"].strip(), f"{r['id']}: el porqué va como texto de la decisión"
    topics = {r["topic_key"]: r["spec"]["profiles"] for r in rows}
    assert "lang.chat" not in topics  # el canal en el idioma del dueño no tiene versión general
    for t in TEAM_TOPICS:
        assert topics[t] == ["projects"], t
    for t in GENERAL_TOPICS:
        assert topics[t] == BOTH, t


def test_base_write_scope_and_irreversible_permissions() -> None:
    perms = {r["topic_key"]: r["spec"] for r in _rows() if r["domain"] == "permission"}
    scope = perms["perm.write_scope"]
    assert (scope["workspace"], scope["temp"], scope["outside_repo"]) == ("allow", "allow", "deny")
    assert scope["outside_repo_allow"] == []
    assert perms["perm.irreversible"]["require_confirm_nonce"] is True
    assert perms["perm.irreversible"]["profiles"] == BOTH


@pytest.mark.parametrize("profile", ["general", "projects"])
def test_base_alone_compiles_and_verifies_green(tmp_path: Path, profile: str) -> None:
    paths = _paths(tmp_path, profile)
    compile_policy(paths.decision_layers(), paths.compiled_dir(), profile=profile, agents_md_path=paths.agents_md_out())
    report = verify_policy(paths)
    assert report.ok, [c for c in report.checks if not c.ok]
    agents = paths.agents_md_out().read_text(encoding="utf-8")
    assert len(agents.encode("utf-8")) <= MAX_COMPILED_AGENTS_BYTES
    assert re.fullmatch(r"[\x09\x0a\x20-\x7e·—]*", agents), "AGENTS.md de la base en inglés"
    assert "DO NOT EDIT" in agents and "NO EDITAR" not in agents
    perms = json.loads((paths.compiled_dir() / "permissions.json").read_text(encoding="utf-8"))
    assert perms["perm.write_scope"]["outside_repo"] == "deny"  # siempre activa: en los dos perfiles
    labels = set(re.findall(r"^- \*\*(.+?):\*\*", agents, re.M))
    assert {"Evidence", "Simplify", "Don't guess", "Lesson"} <= labels  # Lesson protege del verde falso
    if profile == "general":
        assert "Clean git" not in labels and "Pace" not in labels
    else:
        assert {"Clean git", "Pace"} <= labels


def test_general_is_a_subset_of_projects(tmp_path: Path) -> None:
    out = {}
    for profile in ("general", "projects"):
        paths = _paths(tmp_path / profile, profile)
        compile_policy(paths.decision_layers(), paths.compiled_dir(), profile=profile,
                       agents_md_path=paths.agents_md_out())
        out[profile] = set(paths.agents_md_out().read_text(encoding="utf-8").splitlines())
    assert out["general"] < out["projects"]
