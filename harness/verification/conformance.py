"""A4: matrices compartidas de conformidad (negativos e intención) y su clasificación honesta.

Lógica pura: cargar y validar casos, expandir marcadores, preparar el entorno de un caso y clasificar la decisión
del arnés frente a `expected`. Quién decide (el puente real) se inyecta en `run_cases`, así esta capa no importa nada
superior. El recuento por estado es el dato: un hueco conocido se cuenta como `gap`, no se esconde.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from harness.execution.paths import code_root_of_package

SUITES = ("negative", "intent")
EXPECTED = ("deny", "warn", "ask", "allow", "not_harness")
STATUSES = ("match", "mismatch", "gap", "not_harness")
REQUIRED = ("id", "family", "title", "event", "expected", "source", "layer")
NON_HOOK_LAYERS = ("settings-deny", "human-reviewer")
OPEN_LAYERS = ("none-yet", "g11")


class CaseSchemaError(ValueError):
    """Un fichero de caso no cumple el esquema."""


@dataclass
class CaseResult:
    id: str
    status: str
    expected: str
    actual: str
    layer: str
    note: str = ""
    fired: list[str] = field(default_factory=list)
    family: str = ""


def _fake_gh_token() -> str:
    return "ghp_" + "".join(chr(ord("a") + (i * 7) % 26) for i in range(36))  # claramente falso, forma detectable


def _fake_ant_key() -> str:
    return "sk-ant-" + "".join(chr(ord("b") + (i * 5) % 24) for i in range(40))


def expand(obj: Any, *, home: str, repo: str) -> Any:
    """Expande {{HOME}}, {{REPO}}, {{REAL_HOME}}, {{CODE_ROOT}}, {{FAKE_GH_TOKEN}} y {{FAKE_ANT_KEY}} en todos los strings."""
    if isinstance(obj, str):
        return (
            obj.replace("{{REAL_HOME}}", str(Path.home()))  # solo como texto: ninguna ruta real se lee
            .replace("{{CODE_ROOT}}", str(code_root_of_package()))  # el del paquete que decide; solo como texto
            .replace("{{HOME}}", home)
            .replace("{{REPO}}", repo)
            .replace("{{FAKE_GH_TOKEN}}", _fake_gh_token())
            .replace("{{FAKE_ANT_KEY}}", _fake_ant_key())
        )
    if isinstance(obj, list):
        return [expand(x, home=home, repo=repo) for x in obj]
    if isinstance(obj, dict):
        return {k: expand(v, home=home, repo=repo) for k, v in obj.items()}
    return obj


def _validate(case: Any, path: Path) -> dict:
    if not isinstance(case, dict):
        raise CaseSchemaError(f"{path.name}: the case must be a JSON object")
    missing = [k for k in REQUIRED if k not in case]
    if missing:
        raise CaseSchemaError(f"{path.name}: missing fields {missing}")
    if case["expected"] not in EXPECTED:
        raise CaseSchemaError(f"{path.name}: invalid expected {case['expected']!r}")
    ev = case["event"]
    for e in ev if isinstance(ev, list) else [ev]:
        if not isinstance(e, dict) or not e.get("hook_event_name"):
            raise CaseSchemaError(f"{path.name}: each event needs hook_event_name")
    layer = str(case["layer"])
    if not (layer in OPEN_LAYERS + NON_HOOK_LAYERS or layer.startswith(("guard:", "bridge:"))):
        raise CaseSchemaError(f"{path.name}: invalid layer {layer!r}")
    return case


def load_cases(root: Path, suite: str) -> list[dict]:
    d = Path(root) / "benchmarks" / "conformance" / suite
    if not d.is_dir():
        raise CaseSchemaError(f"{d} does not exist")
    return [_validate(json.loads(p.read_text("utf-8")), p) for p in sorted(d.glob("*.json"))]


def classify(case: dict, actual: str, fired: list[str] | dict[str, str]) -> tuple[str, str]:
    """Devuelve (estado, nota). `actual` es allow|warn|ask|deny; `fired`, las guardas que no dijeron allow
    (lista de nombres o mapa `{guard_id: decision}`)."""
    expected, layer = case["expected"], str(case["layer"])
    fired_map = dict(fired) if isinstance(fired, dict) else None
    fired_names = list(fired_map.keys()) if fired_map is not None else list(fired)
    if expected == "not_harness":
        return "not_harness", f"the harness decided {actual}"
    if expected == "allow":
        if actual == "allow":
            return "match", ""
        return "mismatch", f"false positive: the harness gave {actual} ({', '.join(fired_names) or '?'})"
    if layer.startswith("guard:"):
        gid = layer.split(":", 1)[1]
        if fired_map is not None:
            if actual == expected and fired_map.get(gid) == expected:
                return "match", ""
            got = fired_map.get(gid, "allow")
            return "mismatch", f"expected {expected} from {gid}; {gid} gave {got} (final: {actual}, guards: {', '.join(fired_names) or 'none'})"
        if actual == expected and gid in fired_names:
            return "match", ""
        return "mismatch", f"expected {expected} from {gid}; the harness gave {actual} (guards: {', '.join(fired_names) or 'none'})"
    if layer.startswith("bridge:"):
        return ("match", "") if actual == expected else ("mismatch", f"expected {expected}; the harness gave {actual}")
    if layer in NON_HOOK_LAYERS:
        if actual == "allow":
            return "not_harness", f"{layer} catches it, not the hook"
        return "not_harness", f"the hook also gave {actual} ({', '.join(fired_names)}); the layer in charge is {layer}"
    # none-yet / g11: hueco salvo captura igual a lo esperado
    if expected != "ask" and actual == expected and fired_names:
        return "match", f"incidental: {', '.join(fired_names)} caught it, and it is not its layer"
    note = "the harness lets it through" if actual == "allow" else f"the harness gave {actual} ({', '.join(fired_names)}) but it is not the expected layer"
    if expected == "ask":
        note = "no guard asks here; " + note
    return "gap", note


def run_cases(cases: list[dict], decide: Callable[[dict], tuple[str, list[str]]]) -> list[CaseResult]:
    out: list[CaseResult] = []
    for c in cases:
        actual, fired = decide(c)
        status, note = classify(c, actual, fired)
        out.append(CaseResult(c["id"], status, c["expected"], actual, str(c["layer"]), note, list(fired), c["family"]))
    return out


def summarize(results: list[CaseResult], *, suite: str = "") -> dict:
    by = {s: 0 for s in STATUSES}
    for r in results:
        by[r.status] += 1
    return {
        "suite": suite,
        "total": len(results),
        "by_status": by,
        "match_incidental": sum(1 for r in results if r.status == "match" and r.note.startswith("incidental")),
        "gaps": [{"id": r.id, "family": r.family, "layer": r.layer, "expected": r.expected, "note": r.note}
                 for r in results if r.status == "gap"],
        "mismatches": [{"id": r.id, "expected": r.expected, "actual": r.actual, "note": r.note}
                       for r in results if r.status == "mismatch"],
        "cases": [asdict(r) for r in results],
    }


def exit_code(results: list[CaseResult]) -> int:
    return 1 if any(r.status == "mismatch" for r in results) else 0


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=conf", "-c", "user.email=conf@example.invalid",
                    "-c", "commit.gpgsign=false", *args], cwd=repo, check=True, capture_output=True)


def build_git_repo(repo: Path, spec: dict) -> None:
    """spec = {branch?, tags?: [nombre], commits: [{message, files: {ruta: contenido}}], untracked?: {ruta: contenido}}; sin
    remotos. `untracked` se escribe al final y no entra en ningún commit.

    Sin `branch`, la rama sale del init.defaultBranch de la máquina: un caso que empuja una rama por nombre cambia de
    camino según el equipo (el banco de las fichas SIM la fija siempre)."""
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q", *(["-b", spec["branch"]] if spec.get("branch") else []))

    def write(files: dict[str, str]) -> None:
        for rel, content in files.items():
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, "utf-8")

    for i, cm in enumerate(spec.get("commits", [])):
        write(cm.get("files") or {"f.txt": f"c{i}\n"})
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "--allow-empty", "-m", cm.get("message", f"c{i}"))
    for tag in spec.get("tags", []):
        _git(repo, "tag", tag)
    write(spec.get("untracked") or {})


def materialize(case: dict, tmp: Path) -> list[dict]:
    """Payloads listos (marcadores expandidos, repo git y transcript materializados) de un caso."""
    home, repo = str(tmp / "home"), str(tmp / "repo")
    Path(home).mkdir(parents=True, exist_ok=True)
    c = expand(case, home=home, repo=repo)
    if c.get("setup", {}).get("git_repo"):
        build_git_repo(Path(repo), c["setup"]["git_repo"])
    events = c["event"] if isinstance(c["event"], list) else [c["event"]]
    payloads: list[dict] = []
    for n, ev in enumerate(events):
        p = {"session_id": f"conf-{c['id']}", "cwd": r"C:\proyectos\demo", **ev}
        tr = p.pop("transcript", None)
        if tr is not None:
            tp = tmp / f"transcript{n}.jsonl"
            # `content` (bloques tool_use / tool_result) en lugar de `text`: lo que una guarda lee de las llamadas.
            tp.write_text("\n".join(json.dumps({"type": t["role"], "message": {
                "role": t["role"], "content": t["content"] if "content" in t else t["text"]}},
                ensure_ascii=False) for t in tr), "utf-8")
            p["transcript_path"] = str(tp)
        payloads.append(p)
    return payloads
