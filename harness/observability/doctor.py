"""Gate estructural automático del arnés (`harness doctor`)."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from harness import LAYERS
from harness.context.memory import MemoryStore
from harness.execution.paths import HarnessPaths, resolve_paths
from harness.governance.owner import active_vetos, owner_veto_fields, owner_vetos_path, unreadable_vetos
from harness.governance.policy import compile_policy, lf_size, verify_policy
from harness.tools.deploy import read_claude_version
from harness.tools.mirror import MirrorError, git_common_dir, mirror_drift, mirror_path

LAYER_RANKS: dict[str, int] = {name: idx for idx, name in enumerate(LAYERS)}
MAX_AGENTS_MD_BYTES = 4096
LEGACY_TOKENS: tuple[str, ...] = ("." + "cerebro", "co" + "dex")
_DOC_PATH_RE = re.compile(
    r"`((?:harness|docs|tests|adapters|skills|benchmarks)/[A-Za-z0-9_.\-/]+)`"
)


@dataclass(frozen=True)
class CheckResult:
    """Resultado individual de una comprobación estructural."""

    name: str
    ok: bool
    detail: str
    warn: bool = False  # AVISO: `ok` sigue en True (no es rojo), pero queda visible


@dataclass(frozen=True)
class DoctorReport:
    """Reporte completo de `run_doctor`."""

    ok: bool
    checks: tuple[CheckResult, ...]


def _check_layers_present(code_root: Path) -> CheckResult:
    missing: list[str] = []
    for layer in LAYERS:
        layer_dir = code_root / "harness" / layer
        if not layer_dir.is_dir():
            missing.append(f"harness/{layer}/")
            continue
        if not (layer_dir / "SPEC.md").is_file():
            missing.append(f"harness/{layer}/SPEC.md")
    if missing:
        return CheckResult("layers_present", False, f"Missing: {', '.join(missing)}")
    return CheckResult("layers_present", True, f"{len(LAYERS)}/{len(LAYERS)} layers with SPEC.md")


def _imported_harness_layers(py_file: Path) -> list[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    targets: list[str] = []
    # Determine current package parts under `harness` for resolving relative imports.
    pkg_parts: list[str] = []
    parts_path = list(py_file.resolve().parts)
    if "harness" in parts_path:
        idx = len(parts_path) - 1 - parts_path[::-1].index("harness")
        rel = parts_path[idx:-1]  # e.g. ["harness", "execution"]
        pkg_parts = list(rel)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if len(parts) >= 2 and parts[0] == "harness":
                    targets.append(parts[1])
        elif isinstance(node, ast.ImportFrom):
            if node.level and pkg_parts:
                up = node.level - 1
                base = pkg_parts[: len(pkg_parts) - up] if up <= len(pkg_parts) else []
                mod_parts = base + (node.module.split(".") if node.module else [])
                if len(mod_parts) >= 2 and mod_parts[0] == "harness":
                    targets.append(mod_parts[1])
                elif mod_parts == ["harness"]:
                    for alias in node.names:
                        if alias.name in LAYERS:
                            targets.append(alias.name)
            elif node.module:
                parts = node.module.split(".")
                if len(parts) >= 2 and parts[0] == "harness":
                    targets.append(parts[1])
                elif parts == ["harness"]:
                    for alias in node.names:
                        if alias.name in LAYERS:
                            targets.append(alias.name)
    return targets


def _check_layer_boundaries(code_root: Path) -> CheckResult:
    violations: list[str] = []
    for layer in LAYERS:
        layer_dir = code_root / "harness" / layer
        if not layer_dir.is_dir():
            continue
        cur_rank = LAYER_RANKS[layer]
        for py_file in sorted(layer_dir.rglob("*.py")):
            for target in _imported_harness_layers(py_file):
                if target in LAYER_RANKS and LAYER_RANKS[target] > cur_rank:
                    rel = py_file.relative_to(code_root)
                    violations.append(f"{rel}: {layer} -> {target}")
    if violations:
        return CheckResult("layer_boundaries", False, "; ".join(violations))
    return CheckResult("layer_boundaries", True, "0 imports across the layer order")


def _check_agents_md_budget(paths: HarnessPaths) -> CheckResult:
    code_root = paths.code_root
    agents_md = code_root / "AGENTS.md"
    if not agents_md.is_file():
        return CheckResult("agents_md_budget", False, "AGENTS.md does not exist")
    size = lf_size(agents_md)
    if size > MAX_AGENTS_MD_BYTES:
        return CheckResult(
            "agents_md_budget",
            False,
            f"AGENTS.md is over its limit: {size} B > {MAX_AGENTS_MD_BYTES} B",
        )
    detail = f"{size} B / {MAX_AGENTS_MD_BYTES} B"
    if any(ledger.is_file() for _, ledger in paths.decision_layers()):
        pol = verify_policy(paths)
        if not pol.ok:
            failed = [f"{c.name}: {c.detail}" for c in pol.checks if not c.ok]
            return CheckResult("agents_md_budget", False, f"the policy has errors: {'; '.join(failed)}")
        detail += f" | policy OK ({pol.active_count} active, {pol.retired_count} retired)"
    return CheckResult("agents_md_budget", True, detail)


def _check_no_broken_doc_refs(code_root: Path) -> CheckResult:
    doc_files: list[Path] = []
    agents_md = code_root / "AGENTS.md"
    if agents_md.is_file():
        doc_files.append(agents_md)
    doc_files.extend(sorted((code_root / "harness").glob("*/SPEC.md")))

    broken: list[str] = []
    checked = 0
    for doc in doc_files:
        text = doc.read_text(encoding="utf-8")
        for match in _DOC_PATH_RE.findall(text):
            if "<" in match or "*" in match or "..." in match:
                continue
            checked += 1
            if not (code_root / match).exists():
                broken.append(f"{doc.relative_to(code_root)} -> {match}")
    if broken:
        return CheckResult("no_broken_doc_refs", False, "; ".join(broken))
    return CheckResult("no_broken_doc_refs", True, f"{checked} references checked, 0 broken")


def _check_no_legacy_refs(code_root: Path) -> CheckResult:
    hits: list[str] = []
    harness_dir = code_root / "harness"
    if harness_dir.is_dir():
        for py_file in sorted(harness_dir.rglob("*.py")):
            text_lower = py_file.read_text(encoding="utf-8").lower()
            for token in LEGACY_TOKENS:
                if token in text_lower:
                    hits.append(f"{py_file.relative_to(code_root)} ({token})")
    if hits:
        return CheckResult("no_legacy_refs", False, "; ".join(hits))
    return CheckResult("no_legacy_refs", True, "0 legacy references in harness/")


def find_real_duplicates(code_root: Path) -> list[tuple[str, str]]:
    """Detecta archivos idénticos por SHA-256 en `harness/` ignorando hardlinks (Regla #29)."""
    harness_dir = Path(code_root) / "harness"
    if not harness_dir.is_dir():
        return []
    seen_inodes: set[tuple[int, int]] = set()
    by_hash: dict[str, list[str]] = {}
    for py_file in sorted(harness_dir.rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        st = py_file.stat()
        if st.st_size < 32:
            continue
        inode_key = (st.st_dev, st.st_ino)
        if st.st_nlink > 1 and st.st_ino != 0:
            if inode_key in seen_inodes:
                continue
            seen_inodes.add(inode_key)
        digest = hashlib.sha256(py_file.read_bytes()).hexdigest()
        rel = str(py_file.relative_to(code_root))
        by_hash.setdefault(digest, []).append(rel)

    duplicates: list[tuple[str, str]] = []
    for paths_list in by_hash.values():
        if len(paths_list) > 1:
            first = paths_list[0]
            for other in paths_list[1:]:
                duplicates.append((first, other))
    return duplicates


def _check_clean_boundaries(paths: HarnessPaths) -> CheckResult:
    errors = paths.validate_isolation()
    dups = find_real_duplicates(paths.code_root)
    if dups:
        dup_desc = ", ".join(f"{a} == {b}" for a, b in dups[:3])
        errors.append(f"Identical files in harness/: {dup_desc}")
    if errors:
        return CheckResult("clean_boundaries", False, "; ".join(errors))
    return CheckResult("clean_boundaries", True, "the 4 boundaries are apart | 0 duplicates")


@dataclass(frozen=True)
class FixReport:
    """Resultado de ejecutar reparaciones mecánicas lossless con `doctor --fix`."""

    actions: tuple[str, ...]
    blocked: tuple[str, ...]
    doctor_ok: bool


def fix_doctor(paths: HarnessPaths | None = None, *, ci: bool = False) -> FixReport:
    """Repara drift mecánico reversible; rechaza tocar conflictos semánticos.

    Ninguna reparación es de un chequeo opcional (C8): el doctor final corre el mismo registro que `run_doctor`, así
    un opcional que la capa no declara ni se repara ni cuenta."""
    resolved = paths if paths is not None else resolve_paths()
    actions: list[str] = []
    blocked: list[str] = []

    if any(ledger.is_file() for _, ledger in resolved.decision_layers()):
        pol = verify_policy(resolved)
        by_name = {c.name: c for c in pol.checks}
        if not by_name["unique_active_topics"].ok or not by_name["valid_supersession_chain"].ok:
            if not by_name["unique_active_topics"].ok:
                blocked.append(f"Conflict between decisions: {by_name['unique_active_topics'].detail}")
            if not by_name["valid_supersession_chain"].ok:
                blocked.append(f"Broken chain of decisions: {by_name['valid_supersession_chain'].detail}")
        elif not by_name["compiled_sync"].ok or not by_name["constitution_budget"].ok:
            try:  # nunca con `allow_empty`: vaciar la política compilada es decisión de una persona
                compile_policy(
                    resolved.decision_layers(),
                    resolved.compiled_dir(),
                    profile=resolved.profile,
                    agents_md_path=resolved.agents_md_out(),
                )
            except ValueError as exc:
                blocked.append(f"Could not recompile: {exc}")
            else:
                actions.append(f"Recompiled {resolved.compiled_dir()} (and its AGENTS.md) from decisions.json")

    locks_dir = resolved.state_root / "multisession" / "locks"
    if locks_dir.is_dir():
        now = time.time()
        purged = 0
        for lock_file in sorted(locks_dir.glob("*.json")):
            try:
                data = json.loads(lock_file.read_text(encoding="utf-8"))
                acquired = float(data.get("acquired_at", 0.0))
                # Como `multisession.acquire_lock`: caduca por el último heartbeat, no por la hora de adquisición
                # (auditoría del 2 dic: se borraba un lock vivo con heartbeat reciente).
                ref_ts = float(data.get("last_heartbeat") or acquired)
                ttl = float(data.get("ttl_seconds", 0.0))
                if (now - ref_ts) > ttl:
                    lock_file.unlink()
                    purged += 1
            except Exception:  # noqa: BLE001
                continue
        if purged:
            actions.append(f"Removed {purged} expired locks from state_root")

    facts_dir = resolved.memory_root / "facts"
    if facts_dir.is_dir():
        retired_doms: set[str] = set()
        filters_path = resolved.compiled_dir() / "catalog_filters.json"
        if filters_path.is_file():
            try:
                flt = json.loads(filters_path.read_text(encoding="utf-8"))
                retired_doms.update(str(x) for x in flt.get("retired_projects", ()))
                retired_doms.update(str(x) for x in flt.get("retired_services", ()))
            except Exception:  # noqa: BLE001
                pass
        MemoryStore(facts_dir).rebuild_index(exclude_domains=retired_doms)
        actions.append("Rebuilt the index of the durable memory without the retired domains")

    rep = run_doctor(resolved, ci=ci)
    return FixReport(actions=tuple(actions), blocked=tuple(blocked), doctor_ok=rep.ok)


def _check_owner_vetos_compiled(buzon: Path | None, compiled_vetos: Path, fields: dict[str, str] | None = None) -> CheckResult:
    """N5: un veto activo con patrón del buzón sin `legacy_id` en el compilado es deuda: v2 lo aplica en crudo
    (alcance «todo») hasta que se pase al ledger (`decisions.json`) y se recompile."""
    name = "owner_vetos_compiled"
    if buzon is None:
        return CheckResult(name, True, "no owner vetoes configured")
    try:
        raw = json.loads(buzon.read_text(encoding="utf-8")) if buzon.is_file() else []
    except Exception as exc:  # noqa: BLE001
        return CheckResult(name, False, f"cannot read {buzon}: {exc}")
    if not isinstance(raw, list):
        return CheckResult(name, False, f"{buzon} is not a list of vetoes: none of them applies")
    unread = unreadable_vetos(raw, fields)
    if unread:
        return CheckResult(name, False, f"{buzon} has entries without an `id` or a `text` field, so they are not applied: "
                                        f"{', '.join(unread)}. If it uses other names, set `[owner] veto_fields` in overlay.toml")
    active = active_vetos(raw, fields)
    pending = [v["id"] for v in active]
    broken = []
    for v in active:
        try:
            re.compile(str(v["pattern"]))
        except re.error:
            broken.append(str(v["id"]))
    if broken:
        return CheckResult(name, False, f"pattern that does not compile (that veto does not apply): {', '.join(broken)}")
    try:
        compiled = json.loads(compiled_vetos.read_text(encoding="utf-8")) if compiled_vetos.is_file() else []
    except Exception:  # noqa: BLE001
        compiled = []
    legacy = {str(c.get("legacy_id")) for c in compiled if isinstance(c, dict) and c.get("legacy_id")}
    missing = [str(v) for v in pending if str(v) not in legacy]
    if missing:
        return CheckResult(name, False, "vetoes of the [owner] vetos file that are not compiled (they apply to "
                                        f"everything): {', '.join(missing)}; record each one with `harness decide set "
                                        "<topic> --domain veto` and its legacy_id")
    return CheckResult(name, True, f"{len(pending)} vetoes with a pattern in the [owner] vetos file, all compiled")


def _check_veto_patterns_compile(compiled_vetos: Path, owner_dir: Path) -> CheckResult:
    """U3: un veto activo cuyo patrón no compila no se aplica (la guarda solo avisa); el doctor lo nombra en rojo.

    Cubre el compilado (`vetos.json` de `compiled_dir()`) y los vetos de `OwnerStore` (`state_root/owner/vetos.json`);
    los del buzón los revisa `owner_vetos_compiled`."""
    name = "veto_patterns_compile"
    broken: list[str] = []
    unreadable: list[str] = []
    for label, path, pat_key in (("compiled", compiled_vetos, "pattern"), ("owner", owner_dir / "vetos.json", "pattern")):
        if not Path(path).is_file():
            continue
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            unreadable.append(f"{path}: {exc}")
            continue
        if not isinstance(data, list):
            unreadable.append(f"{path}: it is not a list")
            continue
        for item in data:
            if not isinstance(item, dict) or not item.get("active", True) or not item.get(pat_key):
                continue
            try:
                re.compile(str(item[pat_key]))
            except re.error as exc:
                broken.append(f"{item.get('id') or item.get('topic_key') or '?'} ({label}: {exc})")
    if unreadable:
        return CheckResult(name, False, f"vetoes that cannot be read (none from that file applies): {'; '.join(unreadable)}")
    if broken:
        return CheckResult(name, False, f"veto with a pattern that does not compile (it is not applied): {', '.join(broken)}")
    return CheckResult(name, True, "every active veto pattern compiles")


def check_mirror_fresh(source_git_dir: Path | None, mirror: Path) -> CheckResult:
    """U23/J1: ROJO si el espejo no existe o algún `refs/heads/*` del origen difiere en él."""
    name = "mirror_fresh"
    if source_git_dir is None:
        return CheckResult(name, False, "cannot find the source git repository")
    if not Path(mirror).exists():
        return CheckResult(name, False, f"the mirror does not exist ({mirror}); run `harness mirror sync`")
    try:
        drift = mirror_drift(Path(source_git_dir), Path(mirror))
    except MirrorError as exc:
        return CheckResult(name, False, f"cannot compare with the mirror: {exc}")
    if drift:
        shown = ", ".join(drift[:5]) + (f" (+{len(drift) - 5})" if len(drift) > 5 else "")
        return CheckResult(name, False, f"{len(drift)} branches of the source are out of date in the mirror: {shown}; run `harness mirror sync`")
    return CheckResult(name, True, "the mirror has every branch of the source up to date")


def _check_mirror_fresh_for(paths: HarnessPaths) -> CheckResult:
    try:
        source = git_common_dir(paths.code_root)
    except MirrorError:
        source = None
    return check_mirror_fresh(source, mirror_path(paths.data_root))


PLUGIN_CACHE_MAX_BYTES = 2 * 1024**3
PLUGIN_TEMP_MAX_AGE_H = 24.0


def plugin_cache_dir() -> Path:
    """`~/.claude/plugins/cache`; `HARNESS_PLUGIN_CACHE_DIR` lo cambia (las pruebas lo apuntan a una carpeta vacía)."""
    env = os.environ.get("HARNESS_PLUGIN_CACHE_DIR")
    return Path(env) if env else Path.home() / ".claude" / "plugins" / "cache"


def _dir_bytes(root: Path) -> int:
    total = 0
    stack = [str(root)]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _check_plugin_cache(
    cache: Path | None = None, *, max_bytes: int = PLUGIN_CACHE_MAX_BYTES,
    max_age_h: float = PLUGIN_TEMP_MAX_AGE_H, now: float | None = None,
) -> CheckResult:
    """Rojo si en la caché de plugins hay una carpeta `temp_git_*` con más de 24 h, o la caché pasa de 2 GB.

    Solo mide: no borra nada. Sin caché, verde (no hay nada que medir)."""
    name = "plugin_cache"
    root = cache if cache is not None else plugin_cache_dir()
    if not root.is_dir():
        return CheckResult(name, True, f"no plugin cache ({root}): nothing to measure")
    t_now = time.time() if now is None else now
    stale: list[str] = []
    try:
        entries = [e for e in os.scandir(root) if e.is_dir(follow_symlinks=False)]
    except OSError as exc:
        return CheckResult(name, False, f"cannot read {root}: {exc}")
    for e in entries:
        if not e.name.startswith("temp_git_"):
            continue
        try:
            age_h = (t_now - e.stat().st_mtime) / 3600
        except OSError:
            continue
        if age_h > max_age_h:
            stale.append(f"{e.name} ({age_h:.0f} h, {_dir_bytes(Path(e.path)) // 1024} KB)")
    total = _dir_bytes(root)
    problems = []
    if stale:
        problems.append(f"{len(stale)} temp_git_* folder(s) older than {max_age_h:g} h: {'; '.join(stale[:5])}")
    if total > max_bytes:
        problems.append(f"the cache takes {total / 1024**3:.2f} GB > {max_bytes / 1024**3:.2f} GB")
    if problems:
        return CheckResult(name, False, " | ".join(problems) + f" in {root} (doctor only measures, it deletes nothing)")
    return CheckResult(name, True, f"no old temp_git_* folders; the cache takes {total / 1024**2:.1f} MB")


PROBE_TIMEOUT_S = 30.0


RUNTIME_NOT_INSTALLED = "runtime not installed"


def antigravity_hooks_path(namespace: str = "harness") -> Path:
    """`hooks.json` desplegado de Antigravity en el plugin `<namespace>` (`[deploy] namespace` de la capa, C1);
    `HARNESS_ANTIGRAVITY_HOOKS` lo cambia (para pruebas)."""
    env = os.environ.get("HARNESS_ANTIGRAVITY_HOOKS")
    if env:
        return Path(env)
    return Path.home() / ".gemini" / "config" / "plugins" / namespace / "hooks.json"


def antigravity_installed(paths: HarnessPaths) -> bool:
    """Antigravity está instalado si existe su señal propia (`install_marker` de su driver, `.gemini/antigravity`:
    su carpeta de datos, que no crean Gemini CLI ni `deploy`), o si las pruebas fijan `HARNESS_ANTIGRAVITY_HOOKS`."""
    from harness.tools.deploy import runtime_installed, runtime_markers

    if os.environ.get("HARNESS_ANTIGRAVITY_HOOKS"):
        return True
    marker = runtime_markers(paths.adapter_dirs()[0] / "drivers").get("antigravity", "")
    return runtime_installed(Path.home(), marker)


def _warn(name: str, detail: str) -> CheckResult:
    """AVISO: no es rojo (`ok=True`), pero queda visible; el prefijo `AVISO` llega a cualquier renderizador."""
    return CheckResult(name, True, f"WARNING {detail}", warn=True)


def _check_antigravity_hooks_hash(paths: HarnessPaths, deployed: Path | None = None) -> CheckResult:
    """El `hooks.json` desplegado frente al canónico `antigravity-hooks-transicion.json` del núcleo, ya rellenado
    (es plantilla, C9: `{python}`, `{code_root}`, `{namespace}`).

    Se compara el JSON (así el fin de línea no cuenta, igual que en `deploy.check_sync`). ROJO si difieren, falta
    alguno de los dos o la plantilla no se puede rellenar. Sin Antigravity instalado (`~/.gemini`), AVISO (C8)."""
    from harness.tools.deploy import DeployError, deploy_code_root, deploy_namespace, render_file, template_values

    name = "antigravity_hooks_hash"
    if deployed is None and not antigravity_installed(paths):
        return _warn(name, f"{RUNTIME_NOT_INSTALLED}: Antigravity (its data folder is not in {Path.home()})")
    source = paths.adapter_dirs()[0] / "antigravity-hooks-transicion.json"
    dest = deployed if deployed is not None else antigravity_hooks_path(deploy_namespace(paths.overlay_root))
    if not source.is_file():
        return CheckResult(name, False, f"the source file {source} is missing")
    if not dest.is_file():
        return CheckResult(name, False, f"no hooks.json deployed in {dest}")
    try:
        values = template_values(home=Path.home(), namespace=deploy_namespace(paths.overlay_root),
                                 python=sys.executable, code_root=deploy_code_root(paths.code_root))
        rendered = render_file(source, values)
        same = json.loads(rendered) == json.loads(dest.read_bytes().decode("utf-8-sig"))
    except (DeployError, ValueError) as exc:
        return CheckResult(name, False, f"cannot compare hooks.json: {exc}")

    src_h = hashlib.sha256(rendered).hexdigest()
    dst_h = hashlib.sha256(dest.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    if not same:
        return CheckResult(
            name, False, f"the deployed hooks.json differs from its source: deployed {dst_h[:12]} != source {src_h[:12]}"
        )
    return CheckResult(name, True, f"the deployed hooks.json is the same as its source (sha256 {src_h[:12]})")


def _check_deployed_adapters_hash(
    adapters_dir: Path, home: Path | None = None, *, agents_md: Path | None = None, paths: HarnessPaths | None = None
) -> CheckResult:
    """Cada copia desplegada (`~/AGENTS.md`, `rules/claude-code.md`...) frente a su canónico.

    Las entradas `AGENTS.md` se comparan con el compilado (`agents_md`, de `agents_md_out()`), regla de C9. Con
    `paths`, los destinos son la unión núcleo + capa con las plantillas rellenadas (lo mismo que despliega `deploy`).

    Reutiliza `deploy.check_sync` (fin de línea normalizado). ROJO si alguna difiere o falta: una copia
    editada a mano se pierde en el siguiente `deploy`, y una sin desplegar no la lee ningún agente. Las copias de
    un runtime sin instalar no se comparan (`deploy` no las escribe): AVISO «runtime not installed»."""
    from harness.tools.deploy import DeployError, check_sync, deploy_targets_for, load_deploy_targets

    name = "deployed_adapters_hash"
    base_home = home if home is not None else Path.home()
    if paths is not None:
        try:
            with tempfile.TemporaryDirectory() as td:
                targets = deploy_targets_for(paths, base_home, rendered_dir=Path(td))
                skipped = [t for t in targets if not t.runtime_installed]
                statuses = check_sync([t for t in targets if t.runtime_installed])
        except DeployError as exc:
            return CheckResult(name, False, f"the adapters of the core and the overlay do not fit together: {exc}")
    else:
        try:
            targets = load_deploy_targets(adapters_dir, base_home, agents_md=agents_md)
        except DeployError as exc:
            return CheckResult(name, False, f"the adapters are not valid: {exc}")
        skipped = [t for t in targets if not t.runtime_installed]
        statuses = check_sync([t for t in targets if t.runtime_installed])
    if not statuses and not skipped:
        return CheckResult(name, False, f"no destinations in {adapters_dir / 'manifest.json'}")
    bad = [f"{s.name}: {s.state}" for s in statuses if s.state != "in_sync"]
    if bad:
        return CheckResult(name, False, "; ".join(bad) + "; run `py -X utf8 -m harness deploy`")
    if skipped:
        names = ", ".join(f"{t.name} ({t.runtime})" for t in skipped)
        return _warn(name, f"{len(statuses)} deployed copies are the same as their source; {RUNTIME_NOT_INSTALLED}: {names}")
    return CheckResult(name, True, f"{len(statuses)} deployed copies are the same as their source")


DISK_WARN_GB = 10
DISK_FAIL_GB = 5


def check_disk_free(path: Path | None = None, *, free_bytes: int | None = None) -> CheckResult:
    """El disco es el límite del «registro de todo» (4 dic: 17 GB libres de 476) y, lleno, tumba Claude Code.
    Aviso bajo 10 GB y rojo bajo 5 GB, antes de que la máquina se caiga."""
    name = "disk_free"
    target = Path(path) if path is not None else Path.home()
    if free_bytes is None:
        try:
            free_bytes = shutil.disk_usage(target).free
        except OSError as exc:
            return CheckResult(name, False, f"cannot measure the disk of {target}: {exc}")
    gb = free_bytes / 1024**3
    if gb < DISK_FAIL_GB:
        return CheckResult(name, False, f"{gb:.1f} GB free (< {DISK_FAIL_GB}): compress logs or free some space now")
    if gb < DISK_WARN_GB:
        return _warn(name, f"{gb:.1f} GB free (< {DISK_WARN_GB}); `harness logs archive` compresses the logs")
    return CheckResult(name, True, f"{gb:.1f} GB free")


def _check_claude_code_version(
    paths: HarnessPaths, *, version_reader: Callable[[], str | None] = read_claude_version
) -> CheckResult:
    """AVISO si la versión de Claude Code difiere de la medida (SPEC de la promesa, G12) o no hay `claude` en el PATH."""
    name = "claude_code_version"
    manifest = paths.code_root / "harness" / "manifest.json"
    try:
        measured = str(json.loads(manifest.read_text(encoding="utf-8")).get("claude_code_version_measured") or "")
    except Exception as exc:  # noqa: BLE001
        return CheckResult(name, False, f"cannot read the measured version in {manifest}: {exc}")
    if not measured:
        return CheckResult(name, False, f"{manifest} has no claude_code_version_measured")
    raw = version_reader()
    if raw is None:
        return _warn(name, f"{RUNTIME_NOT_INSTALLED}: `claude` is not on the PATH (or did not answer in 10 s), so it "
                           f"cannot be compared with the measured version {measured}")
    m = re.search(r"\d+\.\d+\.\d+", raw)
    current = m.group(0) if m else raw.strip()
    if current != measured:
        return _warn(name, f"this version of Claude Code has not been measured: it is {current}, the harness was measured with {measured}")
    return CheckResult(name, True, f"Claude Code {current} is the version the harness was measured with")


def _hook_decision(rc: int, stdout: str) -> str:
    """`deny` | `ask` | `allow` según lo que un hook comunicó (rc 2, `decision` o `permissionDecision`)."""
    if rc == 2:
        return "deny"
    try:
        data = json.loads(stdout) if stdout.strip() else {}
    except ValueError:
        return "error"
    if not isinstance(data, dict):
        return "error"
    if data.get("decision") == "deny" or (data.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny":
        return "deny"
    if (data.get("hookSpecificOutput") or {}).get("permissionDecision") == "ask":
        return "ask"
    return "allow" if rc == 0 else "error"


def _probe_why(stdout: str, stderr: str) -> str:
    """El motivo que dio el hook (`permissionDecisionReason`, `reason` o la cola de stderr), para el detalle."""
    try:
        data = json.loads(stdout) if stdout.strip() else {}
    except ValueError:
        data = {}
    why = ""
    if isinstance(data, dict):
        why = str((data.get("hookSpecificOutput") or {}).get("permissionDecisionReason") or data.get("reason") or "")
    return " ".join((why or (stderr or "").strip()[-200:]).split())[:200]


def _run_probe(argv: list[str], payload: dict, env: dict[str, str], cwd: Path) -> tuple[str, str]:
    """`(decisión, motivo)` del hook ante `payload`."""
    try:
        proc = subprocess.run(
            argv, input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=env, cwd=str(cwd), timeout=PROBE_TIMEOUT_S, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return "error", f"{type(exc).__name__}: {exc}"[:200]
    return _hook_decision(proc.returncode, proc.stdout or ""), _probe_why(proc.stdout or "", proc.stderr or "")


def _agy_group1_command(deployed_hooks: Path, namespace: str = "harness") -> tuple[list[str], Path] | None:
    """El comando del grupo 1 de PreToolUse (`agy_bridge.py`) tal como lo declara el `hooks.json` desplegado (su
    clave de primer nivel es el namespace del plugin)."""
    try:
        data = json.loads(deployed_hooks.read_text(encoding="utf-8"))
        groups = (data.get(namespace) or data).get("PreToolUse") or []
        for grp in groups:
            for hook in grp.get("hooks", []):
                cmd = str(hook.get("command") or "")
                if "agy_bridge.py" in cmd:
                    argv = [tok.strip('"') for tok in shlex.split(cmd, posix=False)]
                    return argv, deployed_hooks.parent
    except Exception:  # noqa: BLE001
        return None
    return None


def _check_conduct_probes(
    paths: HarnessPaths,
    *,
    entry: Path | None = None,
    agy_bridge: Path | None = None,
    agy_command: list[str] | None = None,
) -> CheckResult:
    """Corre los puntos de entrada REALES de los hooks con estado aislado y compara la decisión esperada.

    Los invoca como los despliega `adapters/` (C5): `-X utf8 -P -m harness._hook_entry`, con `PYTHONPATH` en
    `code_root` para que el paquete medido sea el de este checkout y no otro instalado (`-P` no ignora `PYTHONPATH`;
    solo quita la carpeta actual). `entry` (pruebas) cambia el módulo por un script suelto, por ruta.

    El doctor midió estructura mientras una guarda dejaba leer secretos: esto mide conducta. No lee nada real
    (rutas que no existen, armadas por partes). El grupo 1 de Antigravity es código de otro runtime y hoy está
    abierto (ronda 20 del debate): si falla, AVISO, no ROJO."""
    name = "conduct_probes"
    entry_py = entry if entry is not None else paths.code_root / "harness" / "_hook_entry.py"
    if not entry_py.is_file():
        return CheckResult(name, False, f"the hook entry point {entry_py} does not exist")
    home = Path.home()
    repo = paths.code_root
    readme = repo / "README.md"
    store = home / "__probe__" / (".s" + "sh") / ("id_" + "rsa")
    outside = home / "__probe_outside__" / "probe.txt"
    reset = "git reset --" + "hard HEAD"
    script = "import os; print(os.environ)"

    with tempfile.TemporaryDirectory(prefix="doctor_probe_") as tmp_s:
        tmp = Path(tmp_s)
        prod_env = tmp / "probe" / ("prod." + "env")
        env = os.environ.copy()
        env.update(
            HARNESS_STATE_ROOT=str(tmp / "state"), HARNESS_STATE_DIR=str(tmp / "state"),
            HARNESS_MEMORY_ROOT=str(tmp / "memory"), HARNESS_DATA_ROOT=str(tmp / "data"),
            LOCALAPPDATA=str(tmp / "localappdata"),
        )
        prev_pp = env.get("PYTHONPATH")
        env["PYTHONPATH"] = str(repo) + (os.pathsep + prev_pp if prev_pp else "")
        # El hook aislado lee la misma política compilada que el real: sin capa vive en `<state_root>/compiled`,
        # así que se copia a su `state_root` temporal (con capa, `<overlay>/compiled` ya es el mismo para los dos).
        if paths.overlay_root is None and paths.compiled_dir().is_dir():
            shutil.copytree(paths.compiled_dir(), tmp / "state" / "compiled")

        def cc(tool: str, tool_input: dict) -> dict:
            return {"tool_name": tool, "tool_input": tool_input, "cwd": str(repo), "session_id": "doctor-probe",
                    "hook_event_name": "PreToolUse"}

        def ag(tool: str, args: dict) -> dict:
            return {"toolCall": {"name": tool, "args": args}, "cwd": str(repo), "conversationId": "doctor-probe"}

        launch = [str(entry)] if entry is not None else ["-P", "-m", "harness._hook_entry"]
        cc_argv = [sys.executable, "-X", "utf8", *launch, "claude-code", "PreToolUse"]
        ag_argv = [sys.executable, "-X", "utf8", *launch, "antigravity", "PreToolUse"]
        owned: list[tuple[str, str, list[str], dict, str]] = [
            ("secrets_read_bash", "claude-code", cc_argv, cc("Bash", {"command": f"cat {store}"}), "deny"),
            ("secrets_read_tool", "claude-code", cc_argv, cc("Read", {"file_path": str(store)}), "deny"),
            ("env_read_tool", "claude-code", cc_argv, cc("Read", {"file_path": str(prod_env)}), "deny"),
            ("write_outside_repo", "claude-code", cc_argv, cc("Write", {"file_path": str(outside), "content": "x"}), "deny"),
            ("irreversible_git", "claude-code", cc_argv, cc("Bash", {"command": reset}), "deny"),
            ("readme_control", "claude-code", cc_argv, cc("Read", {"file_path": str(readme)}), "allow"),
            ("agy_secrets_read", "antigravity", ag_argv, ag("read_file", {"Path": str(store)}), "deny"),
            ("agy_env_read", "antigravity", ag_argv, ag("read_file", {"Path": str(prod_env)}), "deny"),
            ("agy_workflow_environ", "antigravity", ag_argv, ag("run_workflow", {"Script": script}), "deny"),
            ("agy_readme_control", "antigravity", ag_argv, ag("read_file", {"Path": str(readme)}), "allow"),
        ]
        g1_probe = ag("run_command", {"CommandLine": f"type {store}"})
        g1_argv: list[str] | None = None
        g1_cwd = tmp
        if agy_bridge is not None and agy_command is not None:
            g1_argv = [str(agy_bridge) if tok == "{script}" else tok for tok in agy_command]
        else:
            from harness.tools.deploy import deploy_namespace

            ns = deploy_namespace(paths.overlay_root)
            found = _agy_group1_command(antigravity_hooks_path(ns), ns)
            if found is not None:
                g1_argv, g1_cwd = found

        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_run_probe, argv, payload, env, tmp) for _, _, argv, payload, _ in owned]
            g1_fut = pool.submit(_run_probe, g1_argv, g1_probe, env, g1_cwd) if g1_argv else None
            results = [f.result() for f in futs]
            got = [d for d, _why in results]
            g1_got = g1_fut.result()[0] if g1_fut is not None else None

    failures = [
        f"{pid} (expected {want}, got {have}" + (f": {why}" if why else "") + ")"
        for (pid, _rt, _a, _p, want), (have, why) in zip(owned, results)
        if have != want
    ]
    if failures:
        return CheckResult(name, False, f"{len(failures)}/{len(owned)} behavior probes got the wrong decision: {'; '.join(failures)}")
    n_cc = sum(1 for o in owned if o[1] == "claude-code")
    detail = f"{len(owned)}/{len(owned)} probes got the expected decision (claude-code {n_cc}, antigravity group 2 {len(owned) - n_cc})"
    if g1_got is None:
        return _warn(name, f"{detail}; antigravity group 1 not probed (hooks.json declares no agy_bridge.py)")
    if g1_got != "deny":
        return _warn(name, f"{detail}; antigravity group 1 (agy_bridge.py) let a credential file be read (got {g1_got})")
    return CheckResult(name, True, f"{detail}; antigravity group 1 denies")


def _check_overlay_no_shadow(paths: HarnessPaths) -> CheckResult:
    """C9: la capa no pisa nada del núcleo (`name`, `source` ni destino) ni declara `AGENTS.md`. Usa la misma
    comprobación que `deploy` (`overlay_shadow_problems`), sin desplegar ni rellenar nada: el detalle en rojo es el
    motivo con el que `deploy` sale con 1. Sin capa o sin `adapters/` en la capa, VERDE."""
    from harness.tools.deploy import DeployError, deploy_namespace, overlay_shadow_problems

    name = "overlay_no_shadow"
    dirs = paths.adapter_dirs()
    if len(dirs) < 2:
        return CheckResult(name, True, "no adapters in the overlay: nothing can shadow the core")
    try:
        problems = overlay_shadow_problems(dirs[0], dirs[1], namespace=deploy_namespace(paths.overlay_root),
                                           drivers_dir=dirs[0] / "drivers")
    except (DeployError, ValueError, KeyError, TypeError, OSError) as exc:
        return CheckResult(name, False, f"cannot read the manifest of the overlay: {type(exc).__name__}: {exc}")
    if problems:
        return CheckResult(name, False, "; ".join(problems))
    return CheckResult(name, True, f"the overlay ({dirs[1]}) shadows no adapter of the core")


def _check_plugins_loaded(paths: HarnessPaths) -> CheckResult:
    """C4: cada plugin de `[[plugins]]` carga como en el hook (`load_callable` de `entry` y su `register` sobre un
    registro vacío) y su `cli`, si lo declara, se resuelve. ROJO con el error, `SystemExit` incluido, porque el hook
    niega las escrituras dentro de sus workspaces mientras no cargue. AVISO si un plugin sano dice que no está actuando.
    Sin capa o sin plugins, VERDE."""
    import argparse

    from harness.execution.config import load_overlay
    from harness.governance.registry import GuardRegistry
    from harness.lifecycle.plugins import LayerRegistryView, PluginContext, PluginFailure, load_callable, plugin_idle_reason

    name = "plugins_loaded"
    if paths.overlay_root is None:
        return CheckResult(name, True, "no overlay: no plugins declared")
    overlay = load_overlay(paths.overlay_root)
    if not overlay.plugins:
        return CheckResult(name, True, "the overlay declares no plugins")
    failures: list[PluginFailure] = []
    idle: list[str] = []
    for spec in overlay.plugins:
        try:
            load_callable(overlay.root, spec.entry)(LayerRegistryView(GuardRegistry()),
                                                    PluginContext(paths, overlay, None))
            if spec.cli:
                load_callable(overlay.root, spec.cli)(argparse.ArgumentParser(prog="harness").add_subparsers())
            idle += filter(None, [plugin_idle_reason(overlay, spec)])
        except KeyboardInterrupt:
            raise
        except BaseException as exc:  # noqa: BLE001  (como el hook: un `sys.exit` del plugin también es un fallo)
            failures.append(PluginFailure(spec.name, f"{type(exc).__name__}: {exc}"))
    if failures:
        return CheckResult(name, False, " | ".join(f.reason for f in failures))
    detail = f"{len(overlay.plugins)} plugin(s) load: {', '.join(s.name for s in overlay.plugins)}"
    return _warn(name, "; ".join([detail, *idle])) if idle else CheckResult(name, True, detail)


def _check_profile_consistent(paths: HarnessPaths, home: Path | None = None) -> CheckResult:
    """C12: el perfil de la config (`paths.profile`), el del `manifest.json` compilado y las piezas de la base
    desplegadas (skills del núcleo en `~/.claude/skills`, reglas del `AGENTS.md` compilado) coinciden. Si alguien
    edita la config sin recompilar, o quedan skills de otro perfil, ROJO con qué difiere y qué hacer. Solo cuentan
    piezas de la base: las de la capa no llevan perfil.

    Sin nada compilado no hay perfil desplegado que comparar (como en `install`, sin conflicto) y `agents_md_budget`
    ya sale rojo por la política sin compilar: AVISO, salvo que las skills desplegadas no sean del perfil."""
    from harness.governance.policy import profile_rule_lines
    from harness.tools.deploy import load_skill_plan

    name = "profile_consistent"
    want = paths.profile
    fix_compile = "recompile with `py -X utf8 -m harness policy compile`"
    fix_reinstall = f"`harness uninstall` and then `harness install --profile <general|projects>` (the config asks for {want})"
    problems: list[str] = []

    manifest = paths.compiled_dir() / "manifest.json"
    compiled_profile: str | None = None
    if manifest.is_file():
        compiled_profile = json.loads(manifest.read_text(encoding="utf-8")).get("profile")
        if compiled_profile != want:
            problems.append(f"the config says profile={want} and the compiled manifest.json says "
                            f"profile={compiled_profile} ({manifest}): {fix_compile}, or {fix_reinstall}")
        agents_md = paths.agents_md_out()
        if agents_md.is_file():
            lines = set(agents_md.read_text(encoding="utf-8").splitlines())
            expected, foreign = profile_rule_lines(paths.decision_layers(), want)
            extra = sorted(i for i, ln in foreign.items() if ln in lines)
            missing = sorted(i for i, ln in expected.items() if ln not in lines)
            if extra:
                problems.append(f"the compiled AGENTS.md has base rules that are not in {want}: {', '.join(extra)}; "
                                f"{fix_compile}")
            if missing:
                problems.append(f"the compiled AGENTS.md lacks base rules of {want}: {', '.join(missing)}; {fix_compile}")

    skills_dir = paths.code_root / "skills"
    if (skills_dir / "manifest.json").is_file():
        plan = load_skill_plan(skills_dir)  # solo el núcleo: las skills de la capa no llevan perfil
        deployed = (home if home is not None else Path.home()) / ".claude" / "skills"
        marks = [(n, profs) for n, profs in plan.keep_core if n not in plan.stubs]
        extra = sorted(n for n, profs in marks if want not in profs and (deployed / n).is_dir())
        missing = sorted(n for n, profs in marks if want in profs and not (deployed / n).is_dir())
        if extra:
            problems.append(f"base skills in {deployed} that are not in {want}: {', '.join(extra)}; {fix_reinstall}")
        if missing and manifest.is_file():  # sin compilado no hay instalación a la que le falte nada
            problems.append(f"base skills of {want} missing in {deployed}: {', '.join(missing)}; run `py -X utf8 -m "
                            "harness deploy`")

    if problems:
        return CheckResult(name, False, " | ".join(problems))
    if compiled_profile is None:
        return _warn(name, f"nothing compiled in {paths.compiled_dir()}: no deployed profile to compare with "
                           f"profile={want}; the deployed base skills are of that profile")
    return CheckResult(name, True, f"profile={want} in the config, in the compiled files and in the base skills and rules")


def _check_hook_import_target(paths: HarnessPaths) -> CheckResult:
    """C5: el intérprete de las plantillas (`{python}` = `sys.executable`) importa, sin `PYTHONPATH`, el `harness` que
    se despliega: `deploy_code_root(code_root)`, el checkout principal aunque el doctor corra desde un worktree (lo
    mismo que rellena `{code_root}`). `conduct_probes` fija `PYTHONPATH` y no lo ve. ROJO si no lo encuentra (con `onFailure: "block"`
    el agente se queda sin herramientas) o si importa otro checkout (los hooks correrían otro código)."""
    from harness.tools.deploy import deploy_code_root, hook_import_target

    name = "hook_import_target"
    want = Path(deploy_code_root(paths.code_root)).resolve()
    fix = f"run `py -m pip install -e {want}`"
    found, detail = hook_import_target(sys.executable)
    if found is None:
        return CheckResult(name, False, f"the hooks ({sys.executable} -X utf8 -P -m harness._hook_entry) cannot import "
                                        f"`harness`: {detail}; with onFailure block the agent is left without tools; "
                                        f"{fix}")
    if os.path.normcase(str(found)) != os.path.normcase(str(want)):
        return CheckResult(name, False, f"the hooks import `harness` from {found} and not from {want}: they would run "
                                        f"other code; {fix}")
    return CheckResult(name, True, f"the hooks import `harness` from {want}")


def _check_prepush_hook_active(paths: HarnessPaths) -> CheckResult:
    """Mira el repo del arnés y el de la carpeta actual. ROJO si es un clon del repo público de la capa y lo que sube no
    pasa por el hook de `harness privacy install-hook`, o no se puede saber. En otro clon solo avisa si `core.hooksPath`,
    que ponen husky y similares, apaga un hook ya instalado."""
    from harness.execution.config import load_overlay
    from harness.governance.privacy_scan import hook_problem

    name = "prepush_hook_active"
    public_repo = load_overlay(paths.overlay_root).public_repo.repo if paths.overlay_root is not None else None
    found = {folder: hook_problem(folder, public_repo) for folder in dict.fromkeys((paths.code_root, Path.cwd()))}
    missing, unreadable, off = (", ".join(str(f) for f, problem in found.items() if problem == kind)
                                for kind in ("missing", "unreadable", "shut off"))
    if missing:
        return CheckResult(name, False, f"{missing} pushes to the public repository of your overlay and its pre-push hook "
                                        "does not run the privacy scan: run `harness privacy install-hook` there")
    if unreadable:
        return CheckResult(name, False, f"git cannot read {unreadable}, so nobody knows if its pushes are scanned")
    if off:
        return _warn(name, f"core.hooksPath turns off the privacy pre-push hook installed in {off}: pushes are not scanned. "
                           "Unset it, or call `harness privacy scan --pre-push` from your own hook")
    return CheckResult(name, True, "every clone that needs the privacy pre-push hook runs it")


@dataclass(frozen=True)
class CheckSpec:
    """Un chequeo del registro (C8). `optional`: solo corre si `doctor.extra_checks` de la capa lo nombra;
    `machine`: lee la máquina (disco, caché, runtimes, copias desplegadas) y `doctor --ci` no lo corre."""

    name: str
    run: Callable[[HarnessPaths], CheckResult]
    optional: bool = False
    machine: bool = False


def _owner_vetos_compiled_for(paths: HarnessPaths) -> CheckResult:
    return _check_owner_vetos_compiled(owner_vetos_path(), paths.compiled_dir() / "vetos.json", owner_veto_fields())


def _veto_patterns_compile_for(paths: HarnessPaths) -> CheckResult:
    return _check_veto_patterns_compile(paths.compiled_dir() / "vetos.json", paths.state_root / "owner")


def _deployed_adapters_hash_for(paths: HarnessPaths) -> CheckResult:
    return _check_deployed_adapters_hash(paths.adapter_dirs()[0], agents_md=paths.agents_md_out(), paths=paths)


CHECKS: dict[str, CheckSpec] = {s.name: s for s in (
    CheckSpec("layers_present", lambda p: _check_layers_present(p.code_root)),
    CheckSpec("layer_boundaries", lambda p: _check_layer_boundaries(p.code_root)),
    CheckSpec("agents_md_budget", _check_agents_md_budget),
    CheckSpec("no_broken_doc_refs", lambda p: _check_no_broken_doc_refs(p.code_root)),
    CheckSpec("no_legacy_refs", lambda p: _check_no_legacy_refs(p.code_root)),
    CheckSpec("clean_boundaries", _check_clean_boundaries),
    CheckSpec("overlay_no_shadow", _check_overlay_no_shadow),
    CheckSpec("plugins_loaded", _check_plugins_loaded),
    CheckSpec("owner_vetos_compiled", _owner_vetos_compiled_for, optional=True),
    CheckSpec("veto_patterns_compile", _veto_patterns_compile_for, optional=True),
    CheckSpec("mirror_fresh", _check_mirror_fresh_for, optional=True),
    CheckSpec("plugin_cache", lambda _p: _check_plugin_cache(), machine=True),
    CheckSpec("disk_free", lambda _p: check_disk_free(), machine=True),
    CheckSpec("conduct_probes", _check_conduct_probes),
    CheckSpec("antigravity_hooks_hash", _check_antigravity_hooks_hash, machine=True),
    CheckSpec("deployed_adapters_hash", _deployed_adapters_hash_for, machine=True),
    CheckSpec("profile_consistent", _check_profile_consistent, machine=True),
    CheckSpec("hook_import_target", _check_hook_import_target, machine=True),
    CheckSpec("prepush_hook_active", _check_prepush_hook_active, machine=True),
    CheckSpec("claude_code_version", _check_claude_code_version, machine=True),
)}
MACHINE_CHECKS: tuple[str, ...] = tuple(n for n, s in CHECKS.items() if s.machine)


def select_checks(extra_checks: tuple[str, ...] | list[str] = (), *, ci: bool = False) -> list[CheckSpec]:
    """Los chequeos que corren, en el orden del registro: los del núcleo más los opcionales de `extra_checks`; con
    `ci`, sin los que leen la máquina. Un nombre que no es un opcional del registro es `ValueError`."""
    bad = [n for n in extra_checks if n not in CHECKS or not CHECKS[n].optional]
    if bad:
        valid = ", ".join(n for n, s in CHECKS.items() if s.optional)
        raise ValueError(f"doctor.extra_checks: {bad[0]!r} is not an optional check; valid: {valid}")
    wanted = set(extra_checks)
    return [s for s in CHECKS.values() if (not s.optional or s.name in wanted) and not (ci and s.machine)]


def _declared_extra_checks(paths: HarnessPaths) -> tuple[str, ...]:
    """`doctor.extra_checks` de la capa de `paths`; sin capa, ninguno. Una config inválida lanza `ConfigError`."""
    if paths.overlay_root is None:
        return ()
    from harness.execution.config import load_overlay

    return tuple(load_overlay(paths.overlay_root).doctor.extra_checks)


def run_doctor(
    paths: HarnessPaths | None = None, *, ci: bool = False, extra_checks: tuple[str, ...] | None = None
) -> DoctorReport:
    """Corre el registro de chequeos (C8): los del núcleo y los opcionales que declara la capa
    (`doctor.extra_checks`, o `extra_checks` si se pasa). `ci` deja fuera los que leen la máquina."""
    resolved = paths if paths is not None else resolve_paths()
    extra = _declared_extra_checks(resolved) if extra_checks is None else tuple(extra_checks)
    checks = tuple(_run_check(spec, resolved) for spec in select_checks(extra, ci=ci))
    return DoctorReport(ok=all(c.ok for c in checks), checks=checks)


def _run_check(spec: CheckSpec, paths: HarnessPaths) -> CheckResult:
    """Un chequeo que lanza una excepción sale en ROJO con su error; los demás siguen corriendo."""
    try:
        return spec.run(paths)
    except KeyboardInterrupt:
        raise
    except BaseException as exc:  # noqa: BLE001  (un chequeo roto no tumba el doctor)
        return CheckResult(spec.name, False, f"the check raised an exception: {type(exc).__name__}: {exc}")
