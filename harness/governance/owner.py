"""Almacén de soberanía del dueño: vetos, hechos confirmados y pedidos."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from harness.governance.owner_turns import owner_prompts, quote_in_owner_turn


def owner_vetos_path() -> Path | None:
    """Fichero de vetos del dueño: `HARNESS_OWNER_VETOS`, si no `owner.vetos` de la capa privada.

    Sin ninguno de los dos devuelve `None`: no hay vetos del dueño y no es un error."""
    env = os.environ.get("HARNESS_OWNER_VETOS")
    if env:
        return Path(env)
    from harness.execution.config import load_config

    overlay = load_config().overlay
    return overlay.owner.vetos if overlay is not None else None


def owner_veto_fields() -> dict[str, str]:
    """Cómo llama ese fichero a sus campos (`owner.veto_fields` de la capa)."""
    from harness.execution.config import load_config

    overlay = load_config().overlay
    return overlay.owner.veto_fields if overlay is not None else {}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class OwnerVeto:
    id: str
    text: str
    pattern: str = ""
    active: bool = True
    created_at: str = field(default_factory=_utc_now_iso)
    match_scope: str = "all"
    owner_quote: str = ""
    owner_turn_hash: str = ""


@dataclass(frozen=True)
class OwnerFact:
    text: str
    created_at: str = field(default_factory=_utc_now_iso)
    closes_id: str = ""


@dataclass(frozen=True)
class OwnerRequest:
    id: str
    title: str
    reason: str
    status: str = "open"
    created_at: str = field(default_factory=_utc_now_iso)


class OwnerStore:
    """Persistencia atómica JSON para vetos, hechos y pedidos del dueño."""

    def __init__(self, owner_dir: Path) -> None:
        self.owner_dir = Path(owner_dir).resolve()
        self.vetos_path = self.owner_dir / "vetos.json"
        self.facts_path = self.owner_dir / "facts.json"
        self.requests_path = self.owner_dir / "requests.json"

    def _read_list(self, path: Path) -> list[dict]:
        if not path.is_file():
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
        return list(data) if isinstance(data, list) else []

    def _write_list(self, path: Path, items: list[dict]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def add_veto(self, veto: OwnerVeto) -> None:
        items = [x for x in self._read_list(self.vetos_path) if x.get("id") != veto.id]
        items.append(asdict(veto))
        self._write_list(self.vetos_path, items)

    def active_vetos(self) -> list[OwnerVeto]:
        return [OwnerVeto(**x) for x in self._read_list(self.vetos_path) if x.get("active", True)]

    def add_fact(self, fact: OwnerFact) -> None:
        items = self._read_list(self.facts_path)
        items.append(asdict(fact))
        self._write_list(self.facts_path, items)

    def search_facts(self, query: str) -> list[OwnerFact]:
        tokens = [t for t in query.lower().split() if t]
        facts = [OwnerFact(**x) for x in self._read_list(self.facts_path)]
        if not tokens:
            return facts
        return [
            f
            for f in facts
            if all(tok in f.text.lower() or tok in f.closes_id.lower() for tok in tokens)
        ]

    def add_request(self, req: OwnerRequest) -> None:
        items = [x for x in self._read_list(self.requests_path) if x.get("id") != req.id]
        items.append(asdict(req))
        self._write_list(self.requests_path, items)

    def open_requests(self) -> list[OwnerRequest]:
        return [
            OwnerRequest(**x)
            for x in self._read_list(self.requests_path)
            if x.get("status", "open") == "open"
        ]


def active_vetos(data: list, fields: Mapping[str, str] | None = None, *, require_pattern: bool = True) -> list[dict]:
    """Los vetos activos de una lista de `{id, text, pattern, active}`, con esos nombres. `fields` dice cómo los llama esa
    lista. Con `require_pattern=False`, también los que no tienen patrón, que no niegan y solo se recuerdan."""
    names = {name: (fields or {}).get(name, name) for name in ("id", "text", "pattern", "active")}
    found = [{**v, **{name: v.get(theirs) for name, theirs in names.items()}, "active": _is_active(v, names)}
             for v in data if isinstance(v, dict)]
    return [v for v in found if v["active"] and v["id"] and (v["pattern"] or not require_pattern)]


def _is_active(veto: dict, names: Mapping[str, str]) -> bool:
    """Sin ninguno de los campos esperados no se sabe cómo llama a cada uno: un `false` es lo único que puede apagarlo. Así
    solo se deja de recordar; negar, no niega, porque no tiene patrón."""
    if any(names[name] in veto for name in ("text", "pattern", "active")):
        return bool(veto.get(names["active"], True))
    return not any(value is False for value in veto.values())


def unreadable_vetos(data: list, fields: Mapping[str, str] | None = None) -> list[str]:
    """Las entradas sin `id` o sin texto, que no se aplican o salen sin decir qué vetan."""
    id_, text = ((fields or {}).get(name, name) for name in ("id", "text"))
    return [str(v[id_]) if isinstance(v, dict) and v.get(id_) else f"entry {n}" for n, v in enumerate(data, 1)
            if not isinstance(v, dict) or not v.get(id_) or text not in v]


def load_owner_vetos(path: Path | None, fields: Mapping[str, str] | None = None, *, require_pattern: bool = True) -> list[dict]:
    """`active_vetos` del fichero de `[owner] vetos`. Uno que no existe, no se lee o no es una lista da `[]`."""
    if path is None or not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    return active_vetos(data, fields, require_pattern=require_pattern) if isinstance(data, list) else []


_SESSION_ID = re.compile(r"[\w.-]{1,120}")
_WINDOWS_RESERVED = re.compile(r"(?i)(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?")
_SEEN_MAX_AGE_S = 7 * 86400
# Sin nombrar fuente: un veto puede venir del compilado, del buzón o de `OwnerStore` (nota de Antigravity, ronda 10).
# U22/G11: solo se anuncia como del dueño lo que lleva su frase verificada en `owner_turns.jsonl`; lo demás sigue
# saliendo (estrecha, y obedecerlo es seguro) pero como restricción registrada sin su frase, nunca como decisión suya.
_HEADER_ALL = "VERIFIED VETOES OF THE OWNER (said in one of their turns; do not do this):"
_HEADER_NEW = ("NEW VERIFIED DECISION OF THE OWNER since this session started (said in one of their turns; it "
               "wins over what the memory or the current plan says):")
_HEADER_UNVERIFIED_ALL = ("ACTIVE RESTRICTIONS recorded without verified words of the owner (count as a restriction, "
                          "not as their decision; do not do this):")
_HEADER_UNVERIFIED_NEW = ("NEW RESTRICTION recorded without verified words of the owner since this session started (it "
                          "counts as a restriction, not as their decision):")


def _clean(text: object) -> str:
    """Texto imprimible en UTF-8: un sustituto suelto (`"\\ud83d"` en el JSON) rompería la huella y la salida."""
    return str(text or "").encode("utf-8", errors="replace").decode("utf-8")


def _text_key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).hexdigest()[:16]


class VetoReminder:
    """Recordatorio de vetos activos (N6), lo que hacía `veto_hook` en `SessionStart` y `UserPromptSubmit`.

    Une compilado, buzón (duros y blandos) y OwnerStore, sin repetir: un veto del buzón nombrado por un compilado
    con `legacy_id` sale una vez, con el texto del compilado. Cada fuente falla por separado: una rota no calla a
    las demás. Los vistos de cada sesión viven en `state_root/vetos_seen/<session_id>.json` como foto
    `{id: huella del texto}` de los activos: un texto cambiado o un veto reactivado se vuelve a avisar.
    `SessionStart` los lista todos y escribe la foto (también vacía, para que el primer veto que llegue en sesión
    viva salga como decisión nueva). `PrePrompt` muestra los que no casan con la foto: un runtime sin
    `SessionStart` los ve en su primer turno y después solo los nuevos. Sin `session_id` válido (vacío, con
    caracteres raros o nombre reservado de Windows) no hay foto posible y se muestran en cada turno: repetir es
    mejor que callar un veto."""

    def __init__(self, state_root: Path, *, compiled_vetos_path: Path | None = None,
                 buzon_path: Path | None = None, owner_store: OwnerStore | None = None,
                 owner_turns_path: Path | None = None, veto_fields: Mapping[str, str] | None = None) -> None:
        self.seen_dir = Path(state_root) / "vetos_seen"
        self.compiled_vetos_path = compiled_vetos_path
        self.buzon_path = buzon_path
        self.veto_fields = veto_fields
        self.owner_store = owner_store
        self.owner_turns_path = owner_turns_path

    def _compiled(self) -> list:
        if self.compiled_vetos_path is None or not self.compiled_vetos_path.is_file():
            return []
        try:
            data = json.loads(self.compiled_vetos_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return []
        return data if isinstance(data, list) else []

    def active(self) -> list[tuple[str, str]]:
        return [(i, t) for i, t, _ok in self.classified()]

    def classified(self) -> list[tuple[str, str, bool]]:
        """`(id, texto, verificado)`: verificado = pasa G11 (`owner_quote` + `owner_turn_hash` en un turno `owner`)."""
        out: dict[str, tuple[str, dict]] = {}
        legacy: set[str] = set()
        for c in self._compiled():
            if isinstance(c, dict) and c.get("active", True) and c.get("id"):
                out.setdefault(_clean(c["id"]), (_clean(c.get("text")), c))
                if c.get("legacy_id"):
                    legacy.add(str(c["legacy_id"]))
        for v in load_owner_vetos(self.buzon_path, self.veto_fields, require_pattern=False):
            if _clean(v["id"]) not in legacy:
                out.setdefault(_clean(v["id"]), (_clean(v["text"]), v))
        if self.owner_store is not None:
            try:
                for v in self.owner_store.active_vetos():
                    out.setdefault(_clean(v.id), (_clean(v.text), asdict(v)))
            except Exception:  # noqa: BLE001 - un OwnerStore roto no calla el compilado ni el buzón
                pass
        prompts: dict[str, str] | None = None
        result: list[tuple[str, str, bool]] = []
        for vid, (text, raw) in out.items():
            text = text or "(the text of this veto cannot be read: run `harness doctor`)"
            ok = False
            if raw.get("owner_quote") and raw.get("owner_turn_hash"):
                try:
                    if prompts is None:
                        prompts = owner_prompts(self.owner_turns_path)
                    ok = quote_in_owner_turn(prompts, raw.get("owner_quote"), raw.get("owner_turn_hash"))
                except Exception:  # noqa: BLE001 - sin almacén legible nada se verifica: sale como restricción
                    ok = False
            result.append((vid, text, ok))
        return result

    def _seen_file(self, session_id: str) -> Path | None:
        sid = session_id or ""
        if not _SESSION_ID.fullmatch(sid) or _WINDOWS_RESERVED.fullmatch(sid):
            return None
        return self.seen_dir / f"{sid}.json"

    def _purge(self) -> None:
        if not self.seen_dir.is_dir():
            return
        limit = datetime.now(timezone.utc).timestamp() - _SEEN_MAX_AGE_S
        stale = [*self.seen_dir.glob("*.json"), *self.seen_dir.glob("*.txt"), *self.seen_dir.glob(".*.tmp")]
        for f in stale:
            try:
                if f.stat().st_mtime < limit:
                    f.unlink()
            except OSError:
                continue

    @staticmethod
    def _read_seen(seen_file: Path) -> dict[str, str] | None:
        try:
            data = json.loads(seen_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except Exception:  # noqa: BLE001 - foto ilegible: se trata como sesión sin foto y se repite
            return None
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else None

    @staticmethod
    def _write_seen(seen_file: Path, snapshot: dict[str, str]) -> None:
        try:
            seen_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = seen_file.with_name(f".{seen_file.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(snapshot, ensure_ascii=False, sort_keys=True), encoding="utf-8")
            tmp.replace(seen_file)
        except OSError:
            pass

    def __call__(self, event_type: Any, session_id: str) -> str:
        kind = str(getattr(event_type, "value", event_type))
        if kind not in ("SessionStart", "PrePrompt"):
            return ""
        vetos = self.classified()
        # La huella incluye si pasa G11: uno que se verifica (o deja de verificarse) se vuelve a avisar.
        snapshot = {i: _text_key(f"{'V' if ok else 'R'}|{t}") for i, t, ok in vetos}
        seen_file = self._seen_file(session_id)
        if kind == "SessionStart":
            self._purge()
            show, new = vetos, False
        else:
            seen = self._read_seen(seen_file) if seen_file is not None else None
            if seen is None:
                show, new = vetos, False
            else:
                show, new = [v for v in vetos if seen.get(v[0]) != snapshot[v[0]]], True
        if seen_file is not None:
            self._write_seen(seen_file, snapshot)
        blocks: list[str] = []
        for ok, header in ((True, _HEADER_NEW if new else _HEADER_ALL),
                           (False, _HEADER_UNVERIFIED_NEW if new else _HEADER_UNVERIFIED_ALL)):
            rows = [f"- {i}: {t}" for i, t, v_ok in show if v_ok is ok]
            if rows:
                blocks.append(("\n").join([header] + rows))
        return ("\n").join(blocks)
