"""Claves de `~/.claude/settings.json` que son del arnés, desplegadas por `harness deploy` (Ola 4.3, T1).

El resto del fichero es del dueño y de la app y no se toca. El canónico (`adapters/claude-code-settings.json`) dice:
- `set`: claves de primer nivel que se fijan tal cual (p. ej. `cleanupPeriodDays`, `statusLine`);
- `hooks`: eventos de hook que son del arnés; en cada uno se quitan las entradas del arnés (`is_harness_command`,
  también con la forma vieja por ruta) y se ponen las del canónico; las ajenas y los demás eventos quedan como están.
En las cadenas, `{python}` es el intérprete que corre el deploy, `{code_root}` la raíz del repo desplegado,
`{home}` el home destino y `{namespace}` el de `[deploy]` (C9); otro marcador es error.

Se apoya en `deploy_targets`: el resultado de la fusión se escribe como fuente en el `state_root` y se despliega
como un destino más, así el respaldo y `deploy --rollback` valen igual que para los demás ficheros. Si el fichero
vivo ya equivale a la fusión, la fuente es una copia byte a byte de él y sale `in_sync` aunque cambie el formato.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

from harness.tools.deploy import AdapterTarget, DeployError, render_str, write_atomic

PATCH_NAME = "claude-code-settings.json"
TARGET_NAME = "claude-settings"


def load_patch(adapters_dir: Path) -> dict[str, Any] | None:
    path = Path(adapters_dir) / PATCH_NAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise DeployError(f"{path}: not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise DeployError(f"{path} is not a JSON object")
    return data


def render(
    node: Any,
    *,
    python: str,
    code_root: str,
    home: str | None = None,
    namespace: str | None = None,
    strict: bool = False,
    where: str = "",
) -> Any:
    """Sustituye los marcadores de C9 (`{python}`, `{code_root}`, `{home}`, `{namespace}`) en las cadenas y en las
    claves, tal cual (las órdenes vivas usan barras invertidas). `strict`: un marcador desconocido o sin valor es
    `TemplateError` (plantillas de `deploy`); sin él queda como está."""
    values = {"python": python, "code_root": code_root, "home": home, "namespace": namespace}

    def _r(n: Any) -> Any:
        if isinstance(n, str):
            return render_str(n, values, strict=strict, where=where)
        if isinstance(n, dict):
            return {_r(k): _r(v) for k, v in n.items()}
        if isinstance(n, list):
            return [_r(v) for v in n]
        return n

    return _r(node)


# Runtimes de `_hook_entry` y eventos de `_aux_entry` que despliegan las plantillas; cambian junto con
# `adapters/drivers/*.json` (`driver_id`) y `harness/_aux_entry.py` (`EVENTS`).
_HOOK_RUNTIMES = "claude-code|antigravity"
_AUX_EVENTS = "notification|permission_request|config_change|statusline"
# Empieza por un intérprete (`"…python…"`, `"….exe"`, `py`, `python`, una ruta a un `.exe`) y sus banderas: una orden
# que solo nombra el módulo o la ruta (`echo -m harness._hook_entry ...`) no es del arnés.
_INTERPRETER = (
    r'^\s*(?:"[^"]*(?:python[^"]*|\.exe)"'
    r'|py(?:thon[\d.]*)?(?:\.exe)?'
    r'|[^\s"]+\.exe'
    r'|/[^\s"]*/python[\d.]*)'
    r'(?:\s+-X\s+\S+|\s+-[A-Za-z]+)*\s+'
)


def _entry(module: str) -> str:
    """El módulo (C5) o la ruta vieja al fichero, entre comillas (puede llevar espacios) o sin ellas."""
    return (rf"(?:-m\s+harness\.{module}|\"[^\"]*[\\/]harness[\\/]{module}\.py\""
            rf"|[^\s\"]*[\\/]harness[\\/]{module}\.py)")


_HARNESS_ENTRY_RE = re.compile(
    _INTERPRETER
    + rf"(?:{_entry('_hook_entry')}\s+(?:{_HOOK_RUNTIMES})\s+\w+|{_entry('_aux_entry')}\s+(?:{_AUX_EVENTS}))\s*$",
    re.IGNORECASE,
)


def is_harness_command(command: str) -> bool:
    """Una orden de hook o de barra es «del arnés» (C5) si tiene la forma que despliegan las plantillas: `-m
    harness._hook_entry <runtime> <evento>` / `-m harness._aux_entry <evento>` o, por compatibilidad con lo ya
    desplegado, la ruta `\\harness\\_hook_entry.py` / `\\harness\\_aux_entry.py`, y nada detrás. Una orden ajena
    que solo nombra esa ruta o ese módulo (un `echo`, otro runtime) no es del arnés y no se borra."""
    return bool(_HARNESS_ENTRY_RE.search(command))


def _foreign_groups(groups: Any, ours: set[str]) -> list[Any]:
    """Los grupos de un evento sin las órdenes del arnés ni las del canónico (`ours`); un grupo que se queda sin
    órdenes desaparece."""
    out: list[Any] = []
    for group in groups if isinstance(groups, list) else []:
        hooks = group.get("hooks") if isinstance(group, dict) else None
        if not isinstance(hooks, list):
            out.append(copy.deepcopy(group))
            continue
        keep = [h for h in hooks if not (isinstance(h, dict) and (is_harness_command(cmd := str(h.get("command") or ""))
                                                               or cmd in ours))]
        if keep:
            out.append({**copy.deepcopy(group), "hooks": copy.deepcopy(keep)})
    return out


def merge(current: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Devuelve una copia de `current` con las claves y los eventos de hook del arnés puestos. En cada evento del
    arnés salen sus entradas (nuevas o con la forma vieja, `is_harness_command`), van primero las del canónico y
    detrás las ajenas en su orden: así no se duplican y una segunda corrida deja el fichero igual."""
    out = copy.deepcopy(current)
    for key, value in (patch.get("set") or {}).items():
        out[key] = copy.deepcopy(value)
    hooks = patch.get("hooks") or {}
    if hooks:
        live = out.setdefault("hooks", {})
        for event, groups in hooks.items():
            ours = {str(h.get("command")) for g in groups if isinstance(g, dict)
                    for h in (g.get("hooks") or []) if isinstance(h, dict)}
            live[event] = copy.deepcopy(groups) + _foreign_groups(live.get(event), ours)
    return out


def _is_harness_value(value: Any) -> bool:
    return isinstance(value, dict) and is_harness_command(str(value.get("command") or ""))


def has_harness_entries(settings: dict[str, Any] | None) -> bool:
    """Alguna orden del arnés en los hooks o en la barra. Un fichero que no se pudo leer (None) cuenta como que sí:
    quien pregunta es para retirar la política que esos hooks necesitan."""
    if settings is None:
        return True
    hooks = settings.get("hooks")
    groups = [g for event in hooks.values() if isinstance(event, list) for g in event] if isinstance(hooks, dict) else []
    return _is_harness_value(settings.get("statusLine")) or any(
        _is_harness_value(h) for g in groups if isinstance(g, dict) for h in g.get("hooks") or [])


def unmerge(current: dict[str, Any], patch: dict[str, Any], original: dict[str, Any] | None = None) -> dict[str, Any]:
    """Lo contrario de `merge` sobre un `settings.json` que el usuario pudo cambiar después (C5): quita de todos los
    eventos las órdenes del arnés (`is_harness_command`) y las del canónico, y cada clave de `set` que sigue con el
    valor del arnés vuelve al de `original` (el fichero de antes de instalar) o desaparece. Lo demás no se toca. Lo
    del arnés que ya hubiera en `original` (de un `deploy` anterior) no es del usuario: no vuelve. Con `original` None
    (no se sabe qué había) solo sale lo que se reconoce como del arnés: un valor suelto igual al suyo pudo ponerlo la
    persona, y se queda."""
    out = copy.deepcopy(current)
    orig = original or {}
    for key, value in (patch.get("set") or {}).items():
        if key not in out:
            continue
        live = out[key]
        if live != value and not _is_harness_value(live):
            continue
        if original is None and not _is_harness_value(live):
            continue
        if key in orig and not _is_harness_value(orig[key]):
            out[key] = copy.deepcopy(orig[key])
        else:
            del out[key]
    hooks = out.get("hooks")
    if not isinstance(hooks, dict):
        return out
    orig_hooks = orig.get("hooks") if isinstance(orig.get("hooks"), dict) else {}
    patch_hooks = patch.get("hooks") or {}
    for event in list(hooks):
        if not isinstance(hooks[event], list):
            continue
        ours = {str(h.get("command")) for g in patch_hooks.get(event, []) if isinstance(g, dict)
                for h in (g.get("hooks") or []) if isinstance(h, dict)}
        kept = _foreign_groups(hooks[event], ours)
        if kept or orig_hooks.get(event) == []:
            hooks[event] = kept
        else:
            del hooks[event]
    if not hooks and orig.get("hooks") != {}:
        del out["hooks"]
    return out


def settings_plan(
    adapters_dir: Path, home: Path, *, python: str, code_root: Path, namespace: str = "harness"
) -> tuple[Path, bytes] | None:
    """`(destino, bytes de la fusión)` sin escribir nada; None si no hay canónico. Un canónico o un `settings.json`
    vivo que no parsean, o un marcador desconocido, son `DeployError`: `deploy` lo valida antes de escribir."""
    patch = load_patch(adapters_dir)
    if patch is None:
        return None
    dest = Path(home) / ".claude" / "settings.json"
    rendered = render(patch, python=python, code_root=str(code_root), home=str(home), namespace=namespace,
                      strict=True, where=PATCH_NAME)
    return dest, merged_bytes(dest.read_bytes() if dest.is_file() else None, rendered, dest)


def merged_bytes(raw: bytes | None, rendered: dict[str, Any], dest: Path) -> bytes:
    """La fusión de la plantilla ya rellenada sobre `raw`, el contenido vivo de `dest` (None si no existe). Si ya
    equivale, devuelve `raw` tal cual."""
    current: dict[str, Any] = {}
    if raw is not None:
        try:
            current = json.loads(raw.decode("utf-8-sig"))
        except ValueError as exc:
            raise DeployError(f"{dest}: not valid JSON: {exc}") from exc
        if not isinstance(current, dict):
            raise DeployError(f"{dest} is not a JSON object")
    merged = merge(current, rendered)
    if raw and merged == current:
        return raw
    return (json.dumps(merged, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def settings_target(
    adapters_dir: Path, home: Path, work_dir: Path, *, python: str, code_root: Path, namespace: str = "harness"
) -> AdapterTarget | None:
    """El destino `settings.json` con su fuente fusionada escrita en `work_dir`; None si no hay canónico."""
    plan = settings_plan(adapters_dir, home, python=python, code_root=code_root, namespace=namespace)
    if plan is None:
        return None
    dest, data = plan
    src = Path(work_dir) / "settings.merged.json"
    write_atomic(src, data)
    return AdapterTarget(name=TARGET_NAME, source=src, destination=dest)
