"""Plugins declarados en la capa (`[[plugins]]` de `overlay.toml`, C4).

Un plugin vive en `<overlay>/plugins/<paquete>/` y expone `register(registry, ctx)` (añade guardas) y, opcional,
`cli(subparsers)` (añade subcomandos). El cargador pone `<overlay>/plugins` en `sys.path` una vez e importa el módulo
de `entry` por nombre (`plugins/demo/plugin.py:register` → `demo.plugin`), así sus imports internos funcionan.

En el hook, un plugin solo se importa para llamadas dentro de sus workspaces: la raíz activa, el `cwd` del evento, el
`file_path` de `Write`/`Edit`/`NotebookEdit` o una ruta absoluta de un comando `Bash`/`PowerShell`. Si falla al cargar,
`broken_plugin_reason` da el motivo con que el hook niega las escrituras y los comandos dentro (fail-closed).

Capa `lifecycle`: no importa de `governance`; el registro llega como argumento (tipado por pato).
"""
from __future__ import annotations

import importlib
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, TextIO

WRITE_TOOLS = frozenset({"Write", "Edit", "NotebookEdit"})
SHELL_TOOLS = frozenset({"Bash", "PowerShell"})
GUARDED_TOOLS = WRITE_TOOLS | SHELL_TOOLS
LAYER_ORIGIN = "layer"

_WRITE_PATH_KEYS = ("file_path", "notebook_path")
_QUOTED_RE = re.compile(r'"([^"]*)"|\'([^\']*)\'')
_ABS_START_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\[^\\\s]|/|~[\\/])")
_ABS_TOKEN_RE = re.compile(r"(?<![\w.~/\\:-])(?:[A-Za-z]:[\\/]|\\\\(?=[^\\\s])|/|~[\\/])[^\s\"'`;|&<>()]*")
_UNC_RE = re.compile(r"^(?:\\\\|//)[^\\/]")
_MSYS_DRIVE_RE = re.compile(r"^/([A-Za-z])(?=/|$)")
# En Windows, `resolve` prueba en el disco cada carpeta que falta, desde el final: con miles tarda segundos y el hook caduca.
# Solo se resuelve el principio, que es donde puede haber algo que exista (Windows corta en 260 salvo que se le pida más).
LONGEST_RESOLVED = 1_000


class PluginLoadError(Exception):
    """La entrada declarada de un plugin no se puede resolver."""


@dataclass(frozen=True)
class PluginContext:
    """Lo que `register` recibe: rutas, config de la capa, raíz de repo activa y la sonda de RAM (pruebas)."""

    paths: Any
    overlay_config: Any
    repo_root: Path | None
    ram_probe: Callable[[], float] | None = None


@dataclass(frozen=True)
class PluginFailure:
    name: str
    error: str

    @property
    def reason(self) -> str:
        return f"plugin {self.name} failed to load: {self.error}; its guards are missing"


class LayerRegistryView:
    """Vista del registro que da a `register` de un plugin: cada guarda que añade queda con origen `layer` (C12)."""

    def __init__(self, registry: Any) -> None:
        self._registry = registry

    def register(self, spec: Any) -> None:
        self._registry.register(spec, origin=LAYER_ORIGIN)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._registry, name)


# --- rutas y workspaces ----------------------------------------------------------------------------------------------

def _resolve(p: Path) -> str:
    text = str(p)
    if os.name != "nt" or len(text) <= LONGEST_RESOLVED:
        return str(p.resolve())
    text = os.path.normpath(os.path.join(os.getcwd(), text))  # como `resolve`: también una `/x` sin unidad
    cut = text.rfind(os.sep, 0, LONGEST_RESOLVED) + 1
    return str(Path(text[:cut]).resolve()).rstrip(os.sep) + os.sep + text[cut:]


def _norm_path(raw: str | Path, cwd: str | None = None) -> str:
    """Ruta resuelta en minúsculas con `/`; una relativa cuelga de `cwd`. `/c/...` (Git Bash) es `c:/...` en Windows."""
    s = str(raw).strip()
    if s.startswith("~"):
        s = os.path.expanduser(s)
    if os.name == "nt":
        s = _MSYS_DRIVE_RE.sub(lambda m: f"{m.group(1)}:", s)
    if _UNC_RE.match(s):
        return s.replace("\\", "/").lower().rstrip("/")
    p = Path(s)
    if not p.is_absolute() and cwd:
        p = Path(cwd) / p
    try:
        out = _resolve(p)
    except (OSError, RuntimeError):
        out = str(p)
    out = out.replace("\\", "/").lower()
    return out.rstrip("/") if len(out) > 1 else out


def _pattern_re(pattern: str) -> re.Pattern[str]:
    first, *middle = (re.escape(part) for part in pattern.replace("\\", "/").lower().split("*"))
    if not middle:
        return re.compile(first)
    # Cada trozo se queda con su primera aparición, sin volver atrás: con `.*a.*b.*c` una ruta repetitiva no acaba.
    return re.compile(first + "".join(f"(?>.*?{part})" for part in middle[:-1]) + ".*" + middle[-1])


def _workspace_test(workspace: str) -> Callable[[str], bool]:
    if "*" in workspace:
        return lambda p, rx=_pattern_re(workspace): rx.fullmatch(p) is not None
    ws = _norm_path(workspace)
    return lambda p: p == ws or p.startswith(ws + "/")


def matches_workspace(path: str | Path, workspace: str) -> bool:
    """True si `path` es la carpeta `workspace` o cuelga de ella, o si casa con el patrón `*` entero (sin mayúsculas)."""
    if not str(path).strip():
        return False
    return _workspace_test(workspace)(_norm_path(path))


def absolute_paths_in_command(command: str) -> list[str]:
    """Rutas absolutas (`C:\\...`, `C:/...`, `\\\\host\\...`, `/...`, `~/...`) de un comando.

    Un tramo entre comillas que es entero una ruta cuenta con sus espacios; además se buscan rutas en todo el texto,
    comillas incluidas, así cuentan las de `bash -c "..."`, `powershell -Command "..."` o `py -c "open(r'...')"`."""
    found: list[str] = []
    for m in _QUOTED_RE.finditer(command):
        text = m.group(1) if m.group(1) is not None else m.group(2)
        if text and _ABS_START_RE.match(text):
            found.append(text)
    found.extend(tok for tok in _ABS_TOKEN_RE.findall(command) if len(tok) > 1)
    return found


def call_paths(
    payload: dict,
    active_repo: Path | None,
    *,
    tool_name: str | None = None,
    tool_input: dict | None = None,
    cwd: str | None = None,
) -> list[str]:
    """Rutas normalizadas que deciden si una llamada está dentro de un workspace (C4).

    `tool_name`, `tool_input` y `cwd` normalizados por el driver ganan a los crudos del payload."""
    cwd = (cwd if cwd is not None else str(payload.get("cwd") or "")).strip()
    tool = tool_name if tool_name is not None else str(payload.get("tool_name") or "")
    if tool_input is None:
        raw_input = payload.get("tool_input")
        tool_input = raw_input if isinstance(raw_input, dict) else {}
    raw: list[tuple[str, str | None]] = []
    if active_repo is not None:
        raw.append((str(active_repo), None))
    if cwd:
        raw.append((cwd, None))
    if tool in WRITE_TOOLS:
        for key in _WRITE_PATH_KEYS:
            val = tool_input.get(key)
            if isinstance(val, str) and val.strip():
                raw.append((val, cwd or None))
    elif tool in SHELL_TOOLS:
        cmd = tool_input.get("command")
        if isinstance(cmd, str):
            raw.extend((p, None) for p in absolute_paths_in_command(cmd))
    norm = {key: _norm_path(*key) for key in set(raw)}  # cada ruta distinta va al disco una sola vez
    return [norm[key] for key in raw]


def inside_workspaces(norm_paths: Iterable[str], workspaces: Iterable[str]) -> bool:
    paths = set(norm_paths)
    return any(test(p) for test in map(_workspace_test, workspaces) for p in paths)


# --- carga -----------------------------------------------------------------------------------------------------------

def module_for_entry(overlay_root: Path, entry: str) -> tuple[str, str]:
    """`plugins/<paquete>/<modulo>.py:<funcion>` → (`<paquete>.<modulo>`, `<funcion>`)."""
    file_part, sep, func = entry.rpartition(":")
    if not sep or not file_part.strip() or not func.strip():
        raise PluginLoadError(f"entry {entry!r} must be '<file>:<function>'")
    rel = Path(file_part)
    if rel.is_absolute() or rel.suffix != ".py" or len(rel.parts) < 2 or rel.parts[0] != "plugins" or ".." in rel.parts:
        raise PluginLoadError(f"entry {entry!r} must point to a .py file under plugins/ of the overlay")
    parts = list(rel.with_suffix("").parts[1:])
    if parts[-1] == "__init__":
        parts.pop()
    if not parts:
        raise PluginLoadError(f"entry {entry!r} must point to a module inside a package under plugins/")
    return ".".join(parts), func


def _import_entry_module(overlay_root: Path, entry: str) -> tuple[Any, str]:
    module_name, func_name = module_for_entry(overlay_root, entry)
    plugins_dir = str((Path(overlay_root) / "plugins").resolve())
    if plugins_dir not in sys.path:
        sys.path.insert(0, plugins_dir)
    return importlib.import_module(module_name), func_name


def load_callable(overlay_root: Path, entry: str) -> Callable[..., Any]:
    module, func_name = _import_entry_module(overlay_root, entry)
    module_name = module.__name__
    fn = getattr(module, func_name, None)
    if not callable(fn):
        raise PluginLoadError(f"{module_name} has no callable {func_name!r}")
    return fn


def _error_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


def register_plugins(
    registry: Any,
    payload: dict,
    *,
    paths: Any,
    overlay_config: Any,
    active_repo: Path | None,
    tool_name: str | None = None,
    tool_input: dict | None = None,
    cwd: str | None = None,
    ram_probe: Callable[[], float] | None = None,
) -> list[PluginFailure]:
    """Carga los plugins cuya llamada cae dentro de sus workspaces y les deja registrar sus guardas (de capa)."""
    specs = getattr(overlay_config, "plugins", ()) if overlay_config is not None else ()
    if not specs:
        return []
    candidates = call_paths(payload, active_repo, tool_name=tool_name, tool_input=tool_input, cwd=cwd)
    failures: list[PluginFailure] = []
    for spec in specs:
        if not inside_workspaces(candidates, spec.workspaces):
            continue
        try:
            fn = load_callable(overlay_config.root, spec.entry)
            fn(LayerRegistryView(registry), PluginContext(paths, overlay_config, active_repo, ram_probe))
        except KeyboardInterrupt:
            raise
        except BaseException as exc:  # noqa: BLE001  (un `sys.exit` del plugin tampoco: niega dentro, C4)
            failures.append(PluginFailure(spec.name, _error_text(exc)))
    return failures


def broken_plugin_reason(failures: Iterable[PluginFailure], tool_name: str) -> str | None:
    """Motivo para negar `tool_name` si algún plugin de esta llamada no cargó; `None` si pasa."""
    fails = list(failures)
    if not fails or tool_name not in GUARDED_TOOLS:
        return None
    return " | ".join(f.reason for f in fails)


def plugin_idle_reason(overlay_config: Any, spec: Any) -> str | None:
    """Por qué el plugin no está actuando, si su módulo lo dice con `idle_reason(overlay_config)` (opcional)."""
    module, _ = _import_entry_module(overlay_config.root, spec.entry)
    fn = getattr(module, "idle_reason", None)
    return fn(overlay_config) if fn is not None else None


def add_plugin_clis(subparsers: Any, overlay_config: Any, *, stderr: TextIO | None = None) -> list[PluginFailure]:
    """Llama `cli(subparsers)` de cada plugin declarado; uno roto avisa por stderr y la CLI sigue sin él."""
    specs = getattr(overlay_config, "plugins", ()) if overlay_config is not None else ()
    failures: list[PluginFailure] = []
    for spec in specs:
        if not spec.cli:
            continue
        try:
            load_callable(overlay_config.root, spec.cli)(subparsers)
        except KeyboardInterrupt:
            raise
        except BaseException as exc:  # noqa: BLE001  (un `sys.exit` del plugin no tumba la CLI)
            fail = PluginFailure(spec.name, _error_text(exc))
            failures.append(fail)
            print(
                f"[harness] warning: plugin {fail.name} failed to load: {fail.error}; its subcommands are missing",
                file=stderr if stderr is not None else sys.stderr,
            )
    return failures


def plugin_sim_entries(overlay_config: Any, *, stderr: TextIO | None = None) -> list[Any]:
    """Fichas SIM de los plugins declarados: `sim_entries()` opcional del módulo de `entry` (las siembra `sim seed`).

    Un plugin sin la función no aporta nada; uno roto avisa por stderr y se salta."""
    specs = getattr(overlay_config, "plugins", ()) if overlay_config is not None else ()
    entries: list[Any] = []
    for spec in specs:
        try:
            module, _ = _import_entry_module(overlay_config.root, spec.entry)
            fn = getattr(module, "sim_entries", None)
            if fn is not None:
                entries.extend(fn())
        except KeyboardInterrupt:
            raise
        except BaseException as exc:  # noqa: BLE001
            print(
                f"[harness] warning: plugin {spec.name} failed to load: {_error_text(exc)}; its SIM entries are missing",
                file=stderr if stderr is not None else sys.stderr,
            )
    return entries
