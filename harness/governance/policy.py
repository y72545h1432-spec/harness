"""Motor único de decisiones del dueño, supersesión en cascada y compilación de políticas."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from harness.execution.config import VALID_PROFILES
from harness.execution.paths import HarnessPaths

VALID_DOMAINS: tuple[str, ...] = (
    "veto",
    "permission",
    "rule",
    "model",
    "project",
    "skill",
    "service",
    "memory",
    "schedule",
    "budget",
)
VALID_STATUSES: tuple[str, ...] = ("active", "superseded", "retired")
VALID_MATCH_SCOPES: tuple[str, ...] = ("command", "path", "config", "content", "all")
MAX_COMPILED_AGENTS_BYTES = 2560

_SKIP_SCAN_DIRS = frozenset(
    {".git", "_archive", "__pycache__", ".pytest_cache", "node_modules", "research", "reports"}
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    """Hash del fichero con los finales de línea normalizados: `core.autocrlf` cambia CRLF/LF entre checkouts y
    dejaba `compiled_sync` en rojo sin que nadie tocara la política (visto al mezclar N5, ronda 10)."""
    return _sha256_bytes(path.read_bytes().replace(b"\r\n", b"\n"))


def lf_size(path: Path) -> int:
    """Bytes del fichero con los fines de línea en LF. Con `core.autocrlf=true` el checkout suma 1 B por línea y un
    `AGENTS.md` dentro del tope en el repo salía ROJO en la carpeta; los topes se miden así, en policy y en doctor."""
    return len(Path(path).read_bytes().replace(b"\r\n", b"\n"))


def _atomic_write_text(path: Path, text: str, *, newline: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8", newline=newline)
    tmp.replace(path)


def _atomic_write_json(path: Path, payload: Any) -> None:
    _atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


@dataclass(frozen=True)
class Decision:
    """Registro inmutable de una decisión del dueño con historial de reemplazo."""

    id: str
    topic_key: str
    domain: str
    title: str
    status: str = "active"
    spec: dict[str, Any] = field(default_factory=dict)
    reason: str = ""
    source: str = "owner_chat"
    decided_at: str = field(default_factory=_utc_now_iso)
    supersedes: str = ""
    superseded_by: str = ""
    superseded_at: str = ""
    retired_at: str = ""
    ghost_tokens: tuple[str, ...] = ()
    reversible: bool = True

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Decision:
        tokens = raw.get("ghost_tokens") or ()
        return cls(
            id=str(raw["id"]),
            topic_key=str(raw["topic_key"]),
            domain=str(raw["domain"]),
            title=str(raw.get("title", "")),
            status=str(raw.get("status", "active")),
            spec=dict(raw.get("spec") or {}),
            reason=str(raw.get("reason", "")),
            source=str(raw.get("source", "owner_chat")),
            decided_at=str(raw.get("decided_at", "")),
            supersedes=str(raw.get("supersedes", "")),
            superseded_by=str(raw.get("superseded_by", "")),
            superseded_at=str(raw.get("superseded_at", "")),
            retired_at=str(raw.get("retired_at", "")),
            ghost_tokens=tuple(str(t) for t in tokens if str(t).strip()),
            reversible=bool(raw.get("reversible", True)),
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["ghost_tokens"] = list(self.ghost_tokens)
        return data


@dataclass(frozen=True)
class PolicyCheckResult:
    """Resultado individual de una comprobación de coherencia de política."""

    name: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class PolicyVerifyReport:
    """Reporte completo de `verify_policy`."""

    ok: bool
    checks: tuple[PolicyCheckResult, ...]
    active_count: int
    superseded_count: int
    retired_count: int


@dataclass(frozen=True)
class GhostHit:
    """Coincidencia de un término de entidad retirada en texto operativo activo."""

    path: str
    line: int
    token: str
    topic_key: str
    snippet: str


class DecisionStore:
    """Persistencia atómica JSON con supersesión en cascada por `topic_key`.

    `id_prefix` fija la familia de ids nuevos (`DEC` del dueño, `BASE` de la base pública, C3)."""

    def __init__(self, decisions_path: Path, *, id_prefix: str = "DEC") -> None:
        self.decisions_path = Path(decisions_path).resolve()
        self.id_prefix = id_prefix

    def load_all(self) -> list[Decision]:
        if not self.decisions_path.is_file():
            return []
        raw = json.loads(self.decisions_path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError(f"{self.decisions_path} is not valid: expected a JSON list")
        return [Decision.from_dict(item) for item in raw]

    def _save_all(self, decisions: Iterable[Decision]) -> None:
        payload = [d.to_dict() for d in decisions]
        _atomic_write_json(self.decisions_path, payload)

    def active_decisions(self, domain: str | None = None) -> list[Decision]:
        items = [d for d in self.load_all() if d.status == "active"]
        if domain is not None:
            items = [d for d in items if d.domain == domain]
        return items

    def history(self, topic_key: str) -> list[Decision]:
        key = topic_key.strip()
        return [d for d in self.load_all() if d.topic_key == key]

    def _next_id(self, existing: list[Decision]) -> str:
        max_num = 0
        pattern = re.compile(re.escape(self.id_prefix) + r"-(\d+)")
        for item in existing:
            m = pattern.fullmatch(item.id)
            if m:
                max_num = max(max_num, int(m.group(1)))
        return f"{self.id_prefix}-{max_num + 1:03d}"

    def set_decision(
        self,
        topic_key: str,
        domain: str,
        title: str,
        spec: dict[str, Any],
        reason: str,
        *,
        source: str = "owner_chat",
        decision_id: str | None = None,
        ghost_tokens: Iterable[str] = (),
        reversible: bool = True,
    ) -> tuple[Decision, list[Decision]]:
        """Registra una nueva decisión activa y marca como `superseded` las previas del mismo tema."""
        key = topic_key.strip()
        if not key:
            raise ValueError("topic_key cannot be empty")
        if domain not in VALID_DOMAINS:
            raise ValueError(f"domain '{domain}' is not valid; use one of: {', '.join(VALID_DOMAINS)}")
        if domain == "veto":
            scope = str(spec.get("match_scope", "all"))
            if scope not in VALID_MATCH_SCOPES:
                raise ValueError(f"match_scope '{scope}' is not valid")

        all_items = self.load_all()
        new_id = decision_id or self._next_id(all_items)
        if any(item.id == new_id for item in all_items):
            raise ValueError(f"a decision with id '{new_id}' already exists")

        now = _utc_now_iso()
        superseded: list[Decision] = []
        updated: list[Decision] = []
        last_prev_id = ""
        for item in all_items:
            if item.topic_key == key and item.status == "active":
                replaced = Decision(
                    id=item.id,
                    topic_key=item.topic_key,
                    domain=item.domain,
                    title=item.title,
                    status="superseded",
                    spec=item.spec,
                    reason=item.reason,
                    source=item.source,
                    decided_at=item.decided_at,
                    supersedes=item.supersedes,
                    superseded_by=new_id,
                    superseded_at=now,
                    retired_at=item.retired_at,
                    ghost_tokens=item.ghost_tokens,
                    reversible=item.reversible,
                )
                superseded.append(replaced)
                updated.append(replaced)
                last_prev_id = item.id
            else:
                updated.append(item)

        clean_tokens = tuple(dict.fromkeys(str(t).strip() for t in ghost_tokens if str(t).strip()))
        created = Decision(
            id=new_id,
            topic_key=key,
            domain=domain,
            title=title.strip() or key,
            status="active",
            spec=dict(spec),
            reason=reason.strip(),
            source=source.strip() or "owner_chat",
            decided_at=now,
            supersedes=last_prev_id,
            ghost_tokens=clean_tokens,
            reversible=reversible,
        )
        updated.append(created)
        self._save_all(updated)
        return created, superseded

    def retire_topic(
        self,
        topic_key: str,
        reason: str,
        *,
        domain: str | None = None,
        source: str = "owner_chat",
        ghost_tokens: Iterable[str] = (),
        tombstone_spec: dict[str, Any] | None = None,
    ) -> list[Decision]:
        """Retira un tema (o crea lápida `retired`, con `tombstone_spec`) y guarda los tokens fantasma a vigilar."""
        key = topic_key.strip()
        if not key:
            raise ValueError("topic_key cannot be empty")

        all_items = self.load_all()
        now = _utc_now_iso()
        extra_tokens = tuple(dict.fromkeys(str(t).strip() for t in ghost_tokens if str(t).strip()))
        retired_list: list[Decision] = []
        updated: list[Decision] = []
        inferred_domain = domain

        for item in all_items:
            if item.topic_key == key:
                inferred_domain = inferred_domain or item.domain
            if item.topic_key == key and item.status == "active":
                merged_tokens = tuple(dict.fromkeys((*item.ghost_tokens, *extra_tokens)))
                merged_reason = reason.strip() or item.reason
                ret = Decision(
                    id=item.id,
                    topic_key=item.topic_key,
                    domain=item.domain,
                    title=item.title,
                    status="retired",
                    spec=item.spec,
                    reason=merged_reason,
                    source=source.strip() or item.source,
                    decided_at=item.decided_at,
                    supersedes=item.supersedes,
                    superseded_by=item.superseded_by,
                    superseded_at=item.superseded_at,
                    retired_at=now,
                    ghost_tokens=merged_tokens,
                    reversible=item.reversible,
                )
                retired_list.append(ret)
                updated.append(ret)
            else:
                updated.append(item)

        if not retired_list:
            resolved_domain = inferred_domain or domain
            if resolved_domain not in VALID_DOMAINS:
                raise ValueError(
                    f"there is no active decision on '{key}'; to retire it anyway, pass a valid domain"
                )
            tombstone = Decision(
                id=self._next_id(all_items),
                topic_key=key,
                domain=resolved_domain,
                title=f"Retired: {key}",
                status="retired",
                spec=dict(tombstone_spec or {}),
                reason=reason.strip(),
                source=source.strip() or "owner_chat",
                decided_at=now,
                retired_at=now,
                ghost_tokens=extra_tokens,
                reversible=True,
            )
            retired_list.append(tombstone)
            updated.append(tombstone)

        self._save_all(updated)
        return retired_list


LAYER_ID_PREFIXES: dict[str, str] = {"base": "BASE", "overlay": "DEC"}
_SINGLE_LAYER_NAME = "overlay"  # un `Path` suelto en `compile_policy` es el ledger de hoy: sin marca de perfil, ids `DEC-`


class LayeredDecisionStore:
    """Ledger por capas (Q2, C3): un `DecisionStore` por capa, de la más baja (`base`) a la más alta (`overlay`).

    Dentro de una capa la supersesión por id es la de siempre; entre capas solo vale el reemplazo por `topic_key`:
    gana la capa más alta, y un tema `retired` en una capa apaga el de las de abajo."""

    def __init__(self, layers: Iterable[tuple[str, Path]]) -> None:
        self.layers: list[tuple[str, Path]] = [(str(name), Path(path)) for name, path in layers]
        names = [name for name, _ in self.layers]
        if not names:
            raise ValueError("LayeredDecisionStore needs at least one layer")
        if len(set(names)) != len(names):
            raise ValueError(f"repeated layers: {names}")
        self._stores = {
            name: DecisionStore(path, id_prefix=LAYER_ID_PREFIXES.get(name, "DEC")) for name, path in self.layers
        }

    @property
    def layer_names(self) -> list[str]:
        return [name for name, _ in self.layers]

    def store(self, layer: str) -> DecisionStore:
        try:
            return self._stores[layer]
        except KeyError:
            raise ValueError(
                f"layer '{layer}' is not loaded (layers: {', '.join(self.layer_names)})"
            ) from None

    def load_layers(self) -> list[tuple[str, list[Decision]]]:
        return [(name, self._stores[name].load_all()) for name in self.layer_names]

    def load_all(self) -> list[tuple[str, Decision]]:
        """Todas las decisiones con su capa, base primero."""
        return [(name, d) for name, items in self.load_layers() for d in items]

    def active(self) -> dict[str, Decision]:
        return _effective_active(self.load_layers())

    def active_rows(self) -> list[tuple[str, Decision]]:
        """Las activas efectivas de `active()` con su capa, en el mismo orden."""
        layered = self.load_layers()
        winners = {id(d) for d in _effective_active(layered).values()}
        return [(name, d) for name, items in layered for d in items if id(d) in winners]

    def history(self, topic_key: str) -> list[Decision]:
        key = topic_key.strip()
        return [d for _, d in self.load_all() if d.topic_key == key]

    def set(self, topic_key: str, domain: str, title: str, spec: dict[str, Any], reason: str, *, layer: str,
            **kwargs: Any) -> tuple[Decision, list[Decision]]:
        store = self.store(layer)
        if layer == "base" and not _valid_base_profiles(spec):
            raise ValueError(f"{topic_key} (base): {_PROFILES_HINT}")
        return store.set_decision(topic_key, domain, title, spec, reason, **kwargs)

    def retire_topic(self, topic_key: str, reason: str, *, layer: str, **kwargs: Any) -> list[Decision]:
        store = self.store(layer)
        key = topic_key.strip()
        if kwargs.get("domain") is None and not any(d.topic_key == key for d in store.load_all()):
            # Retirar en la capa un tema que solo vive abajo (C3): la lápida toma el dominio de la activa de abajo.
            below = self.layer_names[: self.layer_names.index(layer)]
            lower = [d for name, items in self.load_layers() if name in below for d in items
                     if d.topic_key == key and d.status == "active"]
            if lower:
                kwargs["domain"] = lower[-1].domain
        if layer == "base":
            # La lápida de la base solo añade palabras fantasma: protege en los dos perfiles.
            kwargs.setdefault("tombstone_spec", {"profiles": list(VALID_PROFILES)})
        return store.retire_topic(topic_key, reason, **kwargs)


_PROFILES_HINT = (
    f"spec.profiles is missing or not valid; expected {list(VALID_PROFILES)} or ['projects']: every base decision says in "
    "which profiles it applies"
)


def _valid_base_profiles(spec: dict[str, Any]) -> bool:
    """C12: lista no vacía dentro de los perfiles válidos que incluye `projects` (`general` es un subconjunto)."""
    profiles = spec.get("profiles")
    return (
        isinstance(profiles, list)
        and bool(profiles)
        and all(isinstance(p, str) and p in VALID_PROFILES for p in profiles)
        and "projects" in profiles
    )


def _filter_profile(layered: list[tuple[str, list[Decision]]], profile: str) -> list[tuple[str, list[Decision]]]:
    """La base solo aporta las decisiones de `profile`; las demás capas valen siempre (C12)."""
    return [
        (name, [d for d in items if profile in (d.spec.get("profiles") or [])] if name == "base" else items)
        for name, items in layered
    ]


def _effective_active(layered: list[tuple[str, list[Decision]]]) -> dict[str, Decision]:
    """`topic_key -> Decision` activa: la de la capa más alta; un `retired` sin activa en su capa apaga el tema.

    Orden estable: las supervivientes de la base en su orden de ledger y luego las de cada capa superior."""
    winner: dict[str, Decision] = {}
    for _name, items in layered:
        layer_active = {d.topic_key: d for d in items if d.status == "active"}
        layer_retired = {d.topic_key for d in items if d.status == "retired"} - set(layer_active)
        winner.update(layer_active)
        for topic in layer_retired:
            winner.pop(topic, None)
    ordered: dict[str, Decision] = {}
    for _name, items in layered:
        for d in items:
            if winner.get(d.topic_key) is d:
                ordered[d.topic_key] = d
    return ordered


_AGENTS_HEADER = "<!-- AUTO-GENERATED FROM {src} · DO NOT EDIT BY HAND -->\n# AGENTS.md — Harness\n"
AGENTS_HEADER_FILE = "agents_header.md"


def _agents_header(ledger: Path) -> str:
    """La cabecera del `AGENTS.md` compilado: la que la capa traiga en `agents_header.md`, al lado de su ledger, o la de
    fábrica. `{src}` es el ledger, por sus dos últimos tramos (carpeta y fichero)."""
    own = ledger.with_name(AGENTS_HEADER_FILE)
    text = own.read_text(encoding="utf-8") if own.is_file() else _AGENTS_HEADER
    return text.rstrip().replace("{src}", f"{ledger.parent.name}/{ledger.name}")


def _render_compiled_agents_md(rules: list[Decision], other_active: dict[str, Decision], header: str) -> str:
    sorted_rules = sorted(
        rules,
        key=lambda d: (int(d.spec.get("order", 999)), d.topic_key, d.id),
    )
    lines: list[str] = [header, ""]
    for rule in sorted_rules:
        if rule.topic_key == "lang.chat":
            continue
        lines.append(_rule_line(rule))

    lang = other_active.get("lang.chat")
    if lang and lang.spec.get("directive"):
        lines.append(_rule_line(lang))

    return "\n".join(lines).rstrip() + "\n"


def _rule_line(rule: Decision) -> str:
    """La línea de una regla en el `AGENTS.md` compilado. `profile_rule_lines` (doctor `profile_consistent`) busca
    estas mismas líneas: cambian juntas."""
    if rule.topic_key == "lang.chat":
        return f"- **{rule.spec.get('label') or 'Language'}:** {rule.spec['directive']}"
    label = str(rule.spec.get("label") or rule.title).strip()
    directive = str(rule.spec.get("directive") or rule.title).strip()
    return f"- **{label}:** {directive}"


def profile_rule_lines(layers: list[tuple[str, Path]], profile: str) -> tuple[dict[str, str], dict[str, str]]:
    """Reglas de la base frente a `profile` (C12), como líneas del `AGENTS.md` compilado: `(esperadas, ajenas)`, cada
    una `id -> línea`. Esperadas: las de la base del perfil que ganan su tema (la capa puede reemplazarlas). Ajenas:
    las activas de la base que no son del perfil. Las reglas de la capa no llevan perfil y no cuentan."""
    layer_list = _normalize_layers(layers)
    layered = LayeredDecisionStore(layer_list).load_layers()
    base = [d for name, items in layered if name == "base" for d in items
            if d.domain == "rule" and d.status == "active"
            and (d.topic_key != "lang.chat" or d.spec.get("directive"))]  # sin directiva no se compila
    winners = {id(d) for d in _effective_active(_filter_profile(layered, profile)).values()}
    expected = {d.id: _rule_line(d) for d in base if id(d) in winners}
    foreign = {d.id: _rule_line(d) for d in base if profile not in (d.spec.get("profiles") or [])}
    return expected, foreign


def _validate_decisions_integrity(
    decisions: list[Decision],
    *,
    layer: str = "",
    foreign_ids: dict[str, str] | None = None,
    require_profiles: bool = False,
) -> tuple[list[str], list[str]]:
    """Valida invariantes estructurales de decisiones sin efectos secundarios.

    Con capas, `decisions` es una sola capa (`layer`) y `foreign_ids` (id -> capa) las de las demás: un `supersedes`
    a un id de otra capa es el error de C3, no un id inexistente."""
    foreign = foreign_ids or {}
    dup_errors: list[str] = []
    chain_errors: list[str] = []
    by_id: dict[str, Decision] = {}
    active_by_topic: dict[str, list[str]] = {}

    for d in decisions:
        if d.domain not in VALID_DOMAINS:
            chain_errors.append(f"{d.id}: domain '{d.domain}' is not valid")
        if d.status not in VALID_STATUSES:
            chain_errors.append(f"{d.id}: status '{d.status}' is not valid")
        if require_profiles and not _valid_base_profiles(d.spec):
            chain_errors.append(f"{d.id} ({layer}): {_PROFILES_HINT}")
        if d.id in by_id:
            chain_errors.append(f"repeated id '{d.id}'")
        by_id[d.id] = d
        if d.status == "active":
            active_by_topic.setdefault(d.topic_key, []).append(d.id)
        if d.domain == "veto":
            scope = str(d.spec.get("match_scope", "all"))
            if scope not in VALID_MATCH_SCOPES:
                chain_errors.append(f"{d.id}: match_scope '{scope}' is not valid")

    for topic, ids in sorted(active_by_topic.items()):
        if len(ids) > 1:
            dup_errors.append(f"{topic} has {len(ids)} active decisions ({', '.join(ids)})")

    for d in decisions:
        if d.supersedes:
            if d.supersedes not in by_id and d.supersedes in foreign:
                chain_errors.append(
                    f"{d.id} ({layer}) supersedes {d.supersedes} from layer {foreign[d.supersedes]}: "
                    "cross-layer supersession is only by topic_key"
                )
            elif d.supersedes == d.id or d.supersedes not in by_id:
                chain_errors.append(f"{d.id}: supersedes '{d.supersedes}' does not exist")
        if d.superseded_by:
            if d.superseded_by == d.id or d.superseded_by not in by_id:
                chain_errors.append(f"{d.id}: superseded_by '{d.superseded_by}' does not exist")

    return dup_errors, chain_errors


def _normalize_layers(layers: Any) -> list[tuple[str, Path]]:
    """`[(name, path)]` de `HarnessPaths.decision_layers()`; un `Path` suelto es una sola capa (pruebas antiguas)."""
    if isinstance(layers, (str, os.PathLike)):
        return [(_SINGLE_LAYER_NAME, Path(layers).resolve())]
    return [(str(name), Path(path).resolve()) for name, path in layers]


def _validate_layers(layered: list[tuple[str, list[Decision]]]) -> tuple[list[str], list[str]]:
    """Integridad de cada capa por separado, con el error de C3 si un `supersedes` cruza de capa."""
    dup_errors: list[str] = []
    chain_errors: list[str] = []
    multi = len(layered) > 1
    for name, items in layered:
        foreign = {d.id: other for other, other_items in layered if other != name for d in other_items}
        dups, chains = _validate_decisions_integrity(
            items, layer=name, foreign_ids=foreign, require_profiles=name == "base"
        )
        dup_errors.extend(f"{name}: {e}" if multi else e for e in dups)
        chain_errors.extend(chains)
    return dup_errors, chain_errors


def _layers_record(layers: list[tuple[str, Path]]) -> list[dict[str, Any]]:
    """`[{name, path, sha256}]` del manifest; una capa sin fichero todavía queda con `sha256: null`."""
    return [
        {"name": name, "path": str(path), "sha256": _sha256_file(path) if path.is_file() else None}
        for name, path in layers
    ]


def _previous_active_count(compiled_dir: Path) -> int:
    """Activas de la política ya compilada en `compiled_dir` (0 si no hay manifest: instalación limpia).

    Un manifest antiguo sin `counts.active` se cuenta por sus artefactos: vetos más permisos."""
    manifest_path = compiled_dir / "manifest.json"
    if not manifest_path.is_file():
        return 0
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        count = (manifest.get("counts") or {}).get("active")
        if isinstance(count, int):
            return count
    except (ValueError, AttributeError):
        pass
    found = 0
    for name in ("vetos.json", "permissions.json"):
        try:
            found += len(json.loads((compiled_dir / name).read_text(encoding="utf-8")) or [])
        except (OSError, ValueError, TypeError):
            continue
    return found


def compile_policy(
    layers: list[tuple[str, Path]] | Path,
    compiled_dir: Path,
    *,
    profile: str = "general",
    agents_md_path: Path | None = None,
    max_agents_bytes: int = MAX_COMPILED_AGENTS_BYTES,
    allow_empty: bool = False,
) -> dict[str, Any]:
    """Compila el ledger por capas a artefactos derivados verificables y atómicos.

    `layers` sale de `HarnessPaths.decision_layers()` (base primero) y lo compilado de `active()` de las capas.
    Un `Path` suelto es una sola capa con la semántica del ledger de siempre (solo pruebas).
    Se niega a dejar vacía una política compilada que tenía decisiones (sin capa, el hook se quedaría sin
    protecciones), salvo con `allow_empty`."""
    layer_list = _normalize_layers(layers)
    compiled_dir = Path(compiled_dir).resolve()
    layered = LayeredDecisionStore(layer_list).load_layers()
    dup_errors, chain_errors = _validate_layers(layered)
    if dup_errors or chain_errors:
        raise ValueError("; ".join([*dup_errors, *chain_errors]))

    layered = _filter_profile(layered, profile)
    all_decisions = [d for _, items in layered for d in items]
    active_by_topic = _effective_active(layered)
    active = list(active_by_topic.values())
    superseded = [d for d in all_decisions if d.status == "superseded"]
    retired = [d for d in all_decisions if d.status == "retired"]
    top_ledger = layer_list[-1][1]
    if not active and not allow_empty:
        previous = _previous_active_count(compiled_dir)
        if previous > 0:
            raise ValueError(
                f"refusing to replace a compiled policy with {previous} active decisions by an empty one; "
                "set the overlay (HARNESS_OVERLAY or ~/.harness/config.toml) or pass --allow-empty"
            )

    vetos_payload = [
        {
            "id": d.id,
            "topic_key": d.topic_key,
            "text": str(d.spec.get("text") or d.title),
            "pattern": str(d.spec.get("pattern") or ""),
            "match_scope": str(d.spec.get("match_scope") or "all"),
            "active": True,
            **({"legacy_id": str(d.spec["legacy_id"])} if d.spec.get("legacy_id") else {}),
        }
        for d in active
        if d.domain == "veto"
    ]
    permissions_payload = {
        d.topic_key: dict(d.spec)
        for d in sorted(active, key=lambda x: x.topic_key)
        if d.domain == "permission"
    }
    models_payload = {
        d.topic_key: dict(d.spec)
        for d in sorted(active, key=lambda x: x.topic_key)
        if d.domain == "model"
    }

    active_projects = {
        d.topic_key: {"title": d.title, **d.spec}
        for d in sorted(active, key=lambda x: x.topic_key)
        if d.domain == "project"
    }
    retired_projects = sorted(
        {
            d.topic_key.removeprefix("project.")
            for d in retired
            if d.domain == "project"
        }
    )
    retired_skills = sorted(
        {
            str(tok)
            for d in retired
            if d.domain == "skill"
            for tok in (d.ghost_tokens or (d.topic_key.removeprefix("skill."),))
        }
    )
    retired_services = sorted(
        {
            d.topic_key.removeprefix("service.")
            for d in retired
            if d.domain == "service"
        }
    )
    retired_topics = [
        {
            "topic_key": d.topic_key,
            "domain": d.domain,
            "title": d.title,
            "retired_at": d.retired_at,
            "ghost_tokens": list(d.ghost_tokens),
        }
        for d in retired
    ]
    memory_policy = {
        d.topic_key: dict(d.spec)
        for d in sorted(active, key=lambda x: x.topic_key)
        if d.domain == "memory"
    }
    schedule_policy = {
        d.topic_key: dict(d.spec)
        for d in sorted(active, key=lambda x: x.topic_key)
        if d.domain == "schedule"
    }
    budget_policy = {
        d.topic_key: dict(d.spec)
        for d in sorted(active, key=lambda x: x.topic_key)
        if d.domain == "budget"
    }
    catalog_filters_payload = {
        "active_projects": active_projects,
        "retired_projects": retired_projects,
        "retired_skills": retired_skills,
        "retired_services": retired_services,
        "retired_topics": retired_topics,
        "memory_policy": memory_policy,
        "schedule_policy": schedule_policy,
        "budget_policy": budget_policy,
    }

    rendered_agents: str | None = None
    if agents_md_path is not None:
        rules = [d for d in active if d.domain == "rule"]
        rendered_agents = _render_compiled_agents_md(rules, active_by_topic, _agents_header(top_ledger))
        size = len(rendered_agents.encode("utf-8"))
        if size > max_agents_bytes:
            raise ValueError(
                f"the compiled AGENTS.md is over its limit: {size} B > {max_agents_bytes} B"
            )

    compiled_dir.mkdir(parents=True, exist_ok=True)
    files_to_write = {
        "vetos.json": vetos_payload,
        "permissions.json": permissions_payload,
        "models.json": models_payload,
        "catalog_filters.json": catalog_filters_payload,
    }
    artifacts: dict[str, str] = {}
    for filename, payload in files_to_write.items():
        target = compiled_dir / filename
        _atomic_write_json(target, payload)
        artifacts[filename] = _sha256_file(target)

    if agents_md_path is not None and rendered_agents is not None:
        resolved_agents = Path(agents_md_path).resolve()
        _atomic_write_text(resolved_agents, rendered_agents, newline="\n")  # lo mismo que se midió contra el tope
        artifacts["AGENTS.md"] = _sha256_file(resolved_agents)

    layers_record = _layers_record(layer_list)
    manifest = {
        "version": 1,
        "source_sha256": layers_record[-1]["sha256"],
        "profile": profile,
        "layers": layers_record,
        "compiled_at": _utc_now_iso(),
        "counts": {
            "active": len(active),
            "superseded": len(superseded),
            "retired": len(retired),
        },
        "artifacts": artifacts,
    }
    _atomic_write_json(compiled_dir / "manifest.json", manifest)
    return manifest


def _build_token_regex(token: str) -> re.Pattern[str]:
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(token) + r"(?![A-Za-z0-9])", re.IGNORECASE)


def _scan_file_for_tokens(
    file_path: Path,
    token_specs: list[tuple[str, str, re.Pattern[str]]],
    *,
    display_path: str | None = None,
) -> list[GhostHit]:
    try:
        text = file_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return []

    hits: list[GhostHit] = []
    shown = display_path or str(file_path)
    for line_no, line in enumerate(text.splitlines(), start=1):
        for topic_key, token, pattern in token_specs:
            if pattern.search(line):
                hits.append(
                    GhostHit(
                        path=shown,
                        line=line_no,
                        token=token,
                        topic_key=topic_key,
                        snippet=line.strip()[:140],
                    )
                )
    return hits


def sweep_ghosts(
    target_path: Path,
    catalog_filters_path: Path,
    *,
    extensions: tuple[str, ...] = (".md", ".json", ".yaml", ".yml", ".toml"),
) -> list[GhostHit]:
    """Escanea archivo o carpeta buscando menciones fantasma de entidades retiradas."""
    filters = json.loads(Path(catalog_filters_path).read_text(encoding="utf-8"))
    token_specs: list[tuple[str, str, re.Pattern[str]]] = []
    for entry in filters.get("retired_topics", []):
        topic_key = str(entry.get("topic_key", ""))
        for tok in entry.get("ghost_tokens", []):
            clean = str(tok).strip()
            if clean:
                token_specs.append((topic_key, clean, _build_token_regex(clean)))

    if not token_specs:
        return []

    target = Path(target_path)
    if not target.exists():
        raise FileNotFoundError(f"the path to sweep does not exist: {target}")

    files: list[Path] = []
    if target.is_file():
        files = [target]
    else:
        for root, dirs, filenames in os.walk(target):
            dirs[:] = sorted(d for d in dirs if d not in _SKIP_SCAN_DIRS)
            for name in sorted(filenames):
                p = Path(root) / name
                if p.suffix.lower() in extensions:
                    files.append(p)

    all_hits: list[GhostHit] = []
    for f in files:
        rel = str(f.relative_to(target)) if target.is_dir() else str(f)
        all_hits.extend(_scan_file_for_tokens(f, token_specs, display_path=rel))
    return all_hits


def _display_path(path: Path, root: Path) -> str:
    """Ruta relativa a `code_root` si vive dentro; si no (compilado, capa), la ruta absoluta."""
    try:
        return str(path.resolve().relative_to(root))
    except ValueError:
        return str(path)


def verify_policy(
    paths: HarnessPaths,
    *,
    max_agents_bytes: int = MAX_COMPILED_AGENTS_BYTES,
) -> PolicyVerifyReport:
    """Verifica coherencia, cadena de supersesión, sincronía compilada, tope y cero fantasmas.

    Rutas desde `HarnessPaths`: capas de `decision_layers()`, `compiled_dir()` y `agents_md_out()`."""
    root = Path(paths.code_root).resolve()
    layer_list = _normalize_layers(paths.decision_layers())
    compiled_dir = paths.compiled_dir()
    agents_md = paths.agents_md_out()

    layered = LayeredDecisionStore(layer_list).load_layers()
    dup_errors, chain_errors = _validate_layers(layered)
    in_profile = _filter_profile(layered, paths.profile)
    all_decisions = [d for _, items in in_profile for d in items]
    active_count = len(_effective_active(in_profile))
    superseded_count = sum(1 for d in all_decisions if d.status == "superseded")
    retired_count = sum(1 for d in all_decisions if d.status == "retired")

    c1 = PolicyCheckResult(
        "unique_active_topics",
        not dup_errors,
        "no topic has two active decisions" if not dup_errors else "; ".join(dup_errors),
    )
    c2 = PolicyCheckResult(
        "valid_supersession_chain",
        not chain_errors,
        "no broken chains" if not chain_errors else "; ".join(chain_errors),
    )

    manifest_path = compiled_dir / "manifest.json"
    sync_errors: list[str] = []
    if not manifest_path.is_file():
        sync_errors.append(f"nothing compiled in {compiled_dir}: run `harness policy compile`")
    else:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        recorded = {str(e.get("name")): e for e in (manifest.get("layers") or []) if isinstance(e, dict)}
        current = _layers_record(layer_list)
        if not recorded:
            sync_errors.append("manifest.json has no 'layers' (it was compiled before there were layers): recompile")
        else:
            for entry in current:
                old = recorded.get(entry["name"])
                if old is None:
                    sync_errors.append(f"layer '{entry['name']}' is not compiled ({entry['path']})")
                elif old.get("sha256") != entry["sha256"]:
                    # Solo el sha decide: varios checkouts comparten `compiled_dir()` y `path` es informativo.
                    sync_errors.append(f"layer '{entry['name']}' changed and was not recompiled ({entry['path']})")
            for name in sorted(set(recorded) - {e["name"] for e in current}):
                sync_errors.append(f"layer '{name}' is compiled but no longer loaded: recompile")
        artifacts = manifest.get("artifacts") or {}
        expected_keys = ("vetos.json", "permissions.json", "models.json", "catalog_filters.json")
        for key in expected_keys:
            if key not in artifacts:
                sync_errors.append(f"the manifest lacks '{key}'")
        for art_key, expected_sha in artifacts.items():
            art_path = agents_md if art_key == "AGENTS.md" else (compiled_dir / art_key)
            if not art_path.is_file():
                sync_errors.append(f"compiled file missing: {art_key}")
            elif _sha256_file(art_path) != expected_sha:
                sync_errors.append(f"compiled file edited by hand or out of date: {art_key}")

    c3 = PolicyCheckResult(
        "compiled_sync",
        not sync_errors,
        "compiled files up to date" if not sync_errors else "; ".join(sync_errors),
    )

    if not agents_md.is_file():
        c4 = PolicyCheckResult("constitution_budget", False, f"the compiled AGENTS.md is missing ({agents_md}): run `harness policy compile`")
    else:
        size = lf_size(agents_md)
        c4 = PolicyCheckResult(
            "constitution_budget",
            size <= max_agents_bytes,
            f"compiled AGENTS.md: {size} B / {max_agents_bytes} B",
        )

    filters_path = compiled_dir / "catalog_filters.json"
    ghost_hits: list[GhostHit] = []
    if filters_path.is_file():
        filters = json.loads(filters_path.read_text(encoding="utf-8"))
        token_specs = [
            (str(entry["topic_key"]), str(tok), _build_token_regex(str(tok)))
            for entry in filters.get("retired_topics", [])
            for tok in entry.get("ghost_tokens", [])
            if str(tok).strip()
        ]
        if token_specs:
            surfaces: list[Path] = []
            for adapters_dir in paths.adapter_dirs():
                if adapters_dir.is_dir():
                    surfaces.extend(sorted(adapters_dir.glob("*.md")))
            if agents_md.is_file():
                surfaces.append(agents_md)
            # Manifiestos de skills del núcleo y de la capa (C2): la capa despliega sus skills igual que el núcleo.
            skill_roots = [root] + ([Path(paths.overlay_root)] if paths.overlay_root is not None else [])
            for skills_manifest in (r / "skills" / "manifest.json" for r in skill_roots):
                if skills_manifest.is_file():
                    surfaces.append(skills_manifest)
            for rel_compiled in ("permissions.json", "models.json"):
                cp = compiled_dir / rel_compiled
                if cp.is_file():
                    surfaces.append(cp)
            for sf in surfaces:
                ghost_hits.extend(
                    _scan_file_for_tokens(sf, token_specs, display_path=_display_path(sf, root))
                )

    c5 = PolicyCheckResult(
        "no_retired_ghosts",
        not ghost_hits,
        "no mention of a retired topic in the files in use"
        if not ghost_hits
        else f"{len(ghost_hits)} mentions of retired topics: "
        + "; ".join(f"{h.path}:{h.line} ({h.token})" for h in ghost_hits[:5]),
    )

    checks = (c1, c2, c3, c4, c5)
    return PolicyVerifyReport(
        ok=all(c.ok for c in checks),
        checks=checks,
        active_count=active_count,
        superseded_count=superseded_count,
        retired_count=retired_count,
    )
