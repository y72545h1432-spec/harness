"""Configuración del arnés con capa privada (C1 del diseño del harness público).

Solo biblioteca estándar. El home sale de `Path.home()` para que las pruebas lo cambien.
Prioridad de la capa: `HARNESS_OVERLAY` (`none` = sin capa) sobre `~/.harness/config.toml`.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

VALID_PROFILES = ("general", "projects")
VALID_EXTRA_CHECKS = ("mirror_fresh", "owner_vetos_compiled", "veto_patterns_compile")
NAMESPACE_RE = re.compile(r"[a-z0-9-]+")
ENV_OVERLAY = "HARNESS_OVERLAY"


class ConfigError(ValueError):
    """Config inválida; el texto es `invalid harness config: <fichero>: <clave>: <motivo>`."""

    def __init__(self, source: object, key: str, reason: str) -> None:
        self.source, self.key, self.reason = str(source), key, reason
        super().__init__(f"invalid harness config: {source}: {key}: {reason}")


@dataclass(frozen=True)
class ReportConfig:
    repos: tuple[Path, ...] = ()
    buzon: Path | None = None
    # Clase de trabajo -> principios del nombre de sus carpetas; lo que no casa con ninguna es `other`.
    groups: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class OwnerConfig:
    vetos: Path | None = None
    # Cómo llama ese fichero a los campos `id`, `text`, `pattern` y `active`, si los llama de otra manera.
    veto_fields: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class MemoryConfig:
    """`[memory]`: dónde más se guarda memoria durable, en dos expresiones regulares; se suman a las del núcleo."""

    paths: str | None = None  # rutas de fichero
    commands: str | None = None  # órdenes del shell


@dataclass(frozen=True)
class DeployConfig:
    namespace: str = "harness"


@dataclass(frozen=True)
class PublicRepoConfig:
    repo: str | None = None


@dataclass(frozen=True)
class DoctorConfig:
    extra_checks: tuple[str, ...] = ()


@dataclass(frozen=True)
class BoardConfig:
    """`[board]`: el brief del tablero en SessionStart y el registro de cierres en Stop. Que la tabla exista lo enciende."""

    refresh: tuple[str, ...] = ()  # comando que regenera la foto; `{python}` es el intérprete del arnés. Vacío: nunca
    refresh_cwd: Path | None = None
    view_command: str | None = None  # el que se le dice a la persona para ver el tablero entero
    waiting_pattern: str | None = None  # forma de los ids de pedido que se apuntan en `espera`


@dataclass(frozen=True)
class WatchConfig:
    """`[watch]`: el aviso de cambios en la rama principal. El repo de la sesión se mira siempre; `repos` son los demás."""

    repos: tuple[Path, ...] = ()
    rule_files: tuple[str, ...] = ("AGENTS.md", "CLAUDE.md")


@dataclass(frozen=True)
class ProtectedFile:
    """`[[protected_files]]`: un fichero de credenciales que solo tiene esta persona; se protege como los del núcleo."""

    label: str
    pattern: str  # expresión regular que se busca en la ruta o en la orden


@dataclass(frozen=True)
class SimConfig:
    """`[sim]`: el modelo que usas, con el que se comparan las fichas. Sin él, el de la ficha más nueva."""

    current_model: str | None = None


@dataclass(frozen=True)
class PluginSpec:
    name: str
    entry: str
    cli: str | None = None
    workspaces: tuple[str, ...] = ()


@dataclass(frozen=True)
class OverlayConfig:
    root: Path
    report: ReportConfig = ReportConfig()
    owner: OwnerConfig = OwnerConfig()
    deploy: DeployConfig = DeployConfig()
    public_repo: PublicRepoConfig = PublicRepoConfig()
    plugins: tuple[PluginSpec, ...] = ()
    doctor: DoctorConfig = DoctorConfig()
    board: BoardConfig | None = None
    watch: WatchConfig | None = None
    protected_files: tuple[ProtectedFile, ...] = ()
    memory: MemoryConfig = MemoryConfig()
    undeclared_packages: str = "ask"  # `[packages] undeclared`: instalar lo que el proyecto no declara, ¿pregunta o se niega?
    sim: SimConfig = SimConfig()


@dataclass(frozen=True)
class HarnessConfig:
    overlay_root: Path | None
    profile: str
    overlay: OverlayConfig | None
    origins: dict
    warnings: tuple[str, ...]
    config_file: Path


def config_file_path() -> Path:
    return Path.home() / ".harness" / "config.toml"


def _read_toml(path: Path) -> dict:
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(path, "(file)", f"cannot parse TOML ({exc})") from exc
    except OSError as exc:
        raise ConfigError(path, "(file)", f"cannot read ({exc})") from exc


def _warn_unknown(table: dict, known: tuple[str, ...], prefix: str, source: Path, warnings: list[str]) -> None:
    for k in table:
        if k not in known:
            warnings.append(f"{source}: {prefix}{k}: unknown key (ignored)")


def _table(parent: dict, key: str, source: Path) -> dict:
    val = parent.get(key, {})
    if not isinstance(val, dict):
        raise ConfigError(source, key, f"expected a table, got {type(val).__name__}")
    return val


def _opt_str(table: dict, key: str, full: str, source: Path) -> str | None:
    if key not in table:
        return None
    val = table[key]
    if not isinstance(val, str) or not val.strip():
        raise ConfigError(source, full, "expected a non-empty string")
    return val


def _str_list(table: dict, key: str, full: str, source: Path) -> tuple[str, ...]:
    val = table.get(key, [])
    if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val):
        raise ConfigError(source, full, "expected a list of non-empty strings")
    return tuple(val)


def _workspaces(table: dict, full: str, source: Path) -> tuple[str, ...]:
    """Workspaces de un plugin (C4): ruta absoluta, que empiece por `~` o patrón con `*`. Una relativa se resolvería
    contra el `cwd` del proceso, distinto en cada llamada: es error de config."""
    vals = _str_list(table, "workspaces", full, source)
    for ws in vals:
        if "*" not in ws and not ws.startswith("~") and not Path(ws).is_absolute():
            raise ConfigError(source, full, f"workspace {ws!r} must be an absolute path, start with ~ or be a * pattern")
    return vals


def _path(text: str | None) -> Path | None:
    return Path(text).expanduser() if text is not None else None


def _board(data: dict, src: Path, warnings: list[str]) -> BoardConfig | None:
    if "board" not in data:
        return None
    t = _table(data, "board", src)
    _warn_unknown(t, ("refresh", "refresh_cwd", "view_command", "waiting_pattern"), "board.", src, warnings)
    pattern = _opt_str(t, "waiting_pattern", "board.waiting_pattern", src)
    if pattern is not None:
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ConfigError(src, "board.waiting_pattern", f"not a valid regular expression ({exc})") from exc
    return BoardConfig(
        refresh=_str_list(t, "refresh", "board.refresh", src),
        refresh_cwd=_path(_opt_str(t, "refresh_cwd", "board.refresh_cwd", src)),
        view_command=_opt_str(t, "view_command", "board.view_command", src),
        waiting_pattern=pattern,
    )


def _watch(data: dict, src: Path, warnings: list[str]) -> WatchConfig | None:
    if "watch" not in data:
        return None
    t = _table(data, "watch", src)
    _warn_unknown(t, ("repos", "rule_files"), "watch.", src, warnings)
    repos = tuple(Path(p).expanduser() for p in _str_list(t, "repos", "watch.repos", src))
    for repo in repos:
        if not repo.is_absolute():  # se resolvería contra el `cwd` de cada llamada
            raise ConfigError(src, "watch.repos", f"{str(repo)!r} must be an absolute path or start with ~")
    rules = _str_list(t, "rule_files", "watch.rule_files", src) if "rule_files" in t else WatchConfig.rule_files
    return WatchConfig(repos=repos, rule_files=rules)


def _required(table: dict, key: str, prefix: str, src: Path) -> str:
    value = _opt_str(table, key, f"{prefix}.{key}", src)
    if value is None:
        raise ConfigError(src, f"{prefix}.{key}", "required")
    return value


def _opt_regex(table: dict, key: str, full: str, src: Path) -> str | None:
    """Una expresión regular, o None. Una que casa con el texto vacío casaría con todo: es un error."""
    pattern = _opt_str(table, key, full, src)
    if pattern is None:
        return None
    try:
        matches_all = re.compile(pattern).search("") is not None
    except re.error as exc:
        raise ConfigError(src, full, f"not a valid regular expression ({exc})") from exc
    if matches_all:
        raise ConfigError(src, full, "matches an empty text, so it would match everything")
    return pattern


def _veto_fields(own: dict, src: Path) -> dict[str, str]:
    fields = own.get("veto_fields", {})
    if not isinstance(fields, dict) or not all(isinstance(v, str) and v.strip() for v in fields.values()):
        raise ConfigError(src, "owner.veto_fields", "expected a table of field names")
    if unknown := set(fields) - {"id", "text", "pattern", "active"}:
        raise ConfigError(src, "owner.veto_fields", f"unknown field {min(unknown)!r}; valid: id, text, pattern, active")
    return dict(fields)


def _protected_files(data: dict, src: Path, warnings: list[str]) -> tuple[ProtectedFile, ...]:
    tables = data.get("protected_files", [])
    if not isinstance(tables, list) or not all(isinstance(t, dict) for t in tables):
        raise ConfigError(src, "protected_files", "expected a list of tables ([[protected_files]])")
    found = []
    for i, t in enumerate(tables):
        pre = f"protected_files[{i}]"
        _warn_unknown(t, ("label", "pattern"), f"{pre}.", src, warnings)
        rule = ProtectedFile(_required(t, "label", pre, src), _required(t, "pattern", pre, src))
        _opt_regex(t, "pattern", f"{pre}.pattern", src)
        found.append(rule)
    return tuple(found)


def _load_overlay(root: Path, warnings: list[str]) -> OverlayConfig:
    src = root / "overlay.toml"
    data = _read_toml(src)
    _warn_unknown(data, ("report", "owner", "deploy", "public_repo", "plugins", "doctor", "board", "watch",
                         "protected_files", "packages", "memory", "sim"), "", src, warnings)

    rep = _table(data, "report", src)
    _warn_unknown(rep, ("repos", "buzon", "groups"), "report.", src, warnings)
    groups = rep.get("groups", {})
    if not isinstance(groups, dict):
        raise ConfigError(src, "report.groups", "expected a table of lists of folder names")
    report = ReportConfig(
        repos=tuple(Path(p).expanduser() for p in _str_list(rep, "repos", "report.repos", src)),
        buzon=_path(_opt_str(rep, "buzon", "report.buzon", src)),
        groups={k: _str_list(groups, k, f"report.groups.{k}", src) for k in groups},
    )

    own = _table(data, "owner", src)
    _warn_unknown(own, ("vetos", "veto_fields"), "owner.", src, warnings)
    owner = OwnerConfig(vetos=_path(_opt_str(own, "vetos", "owner.vetos", src)), veto_fields=_veto_fields(own, src))

    dep = _table(data, "deploy", src)
    _warn_unknown(dep, ("namespace",), "deploy.", src, warnings)
    ns = dep.get("namespace", "harness")
    if not isinstance(ns, str) or not NAMESPACE_RE.fullmatch(ns):
        raise ConfigError(src, "deploy.namespace", f"must match {NAMESPACE_RE.pattern}, got {ns!r}")

    pub = _table(data, "public_repo", src)
    _warn_unknown(pub, ("repo",), "public_repo.", src, warnings)
    public_repo = PublicRepoConfig(repo=_opt_str(pub, "repo", "public_repo.repo", src))

    doc = _table(data, "doctor", src)
    _warn_unknown(doc, ("extra_checks",), "doctor.", src, warnings)
    extra = _str_list(doc, "extra_checks", "doctor.extra_checks", src)
    bad = [n for n in extra if n not in VALID_EXTRA_CHECKS]
    if bad:
        raise ConfigError(
            src, "doctor.extra_checks", f"unknown check {bad[0]!r}; valid: {', '.join(VALID_EXTRA_CHECKS)}"
        )

    pkgs = _table(data, "packages", src)
    _warn_unknown(pkgs, ("undeclared",), "packages.", src, warnings)
    undeclared = pkgs.get("undeclared", "ask")
    if undeclared not in ("ask", "deny"):
        raise ConfigError(src, "packages.undeclared", f"must be ask or deny, got {undeclared!r}")

    mem = _table(data, "memory", src)
    _warn_unknown(mem, ("paths", "commands"), "memory.", src, warnings)

    sim = _table(data, "sim", src)
    _warn_unknown(sim, ("current_model",), "sim.", src, warnings)

    raw_plugins = data.get("plugins", [])
    if not isinstance(raw_plugins, list) or not all(isinstance(p, dict) for p in raw_plugins):
        raise ConfigError(src, "plugins", "expected a list of tables ([[plugins]])")
    plugins: list[PluginSpec] = []
    for i, p in enumerate(raw_plugins):
        pre = f"plugins[{i}]"
        _warn_unknown(p, ("name", "entry", "cli", "workspaces"), f"{pre}.", src, warnings)
        name = _required(p, "name", pre, src)
        entry = _required(p, "entry", pre, src)
        plugins.append(
            PluginSpec(
                name=name,
                entry=entry,
                cli=_opt_str(p, "cli", f"{pre}.cli", src),
                workspaces=_workspaces(p, f"{pre}.workspaces", src),
            )
        )

    return OverlayConfig(
        root=root,
        report=report,
        owner=owner,
        deploy=DeployConfig(namespace=ns),
        public_repo=public_repo,
        plugins=tuple(plugins),
        doctor=DoctorConfig(extra_checks=extra),
        board=_board(data, src, warnings),
        watch=_watch(data, src, warnings),
        protected_files=_protected_files(data, src, warnings),
        memory=MemoryConfig(*(_opt_regex(mem, k, f"memory.{k}", src) for k in ("paths", "commands"))),
        undeclared_packages=undeclared,
        sim=SimConfig(current_model=_opt_str(sim, "current_model", "sim.current_model", src)),
    )


def load_overlay(root: Path) -> OverlayConfig:
    """`overlay.toml` de una capa ya elegida (los avisos se descartan); lanza `ConfigError` como `load_config`."""
    return _load_overlay(Path(root), [])


def load_config() -> HarnessConfig:
    """Resuelve capa y perfil; lanza `ConfigError` ante cualquier fallo de C1."""
    warnings: list[str] = []
    cfg_file = config_file_path()
    origins: dict[str, str] = {"overlay": "default (no overlay)", "profile": "default"}

    file_overlay: str | None = None
    profile = "general"
    if cfg_file.is_file():
        data = _read_toml(cfg_file)
        _warn_unknown(data, ("harness",), "", cfg_file, warnings)
        h = _table(data, "harness", cfg_file)
        _warn_unknown(h, ("overlay", "profile"), "", cfg_file, warnings)
        file_overlay = _opt_str(h, "overlay", "overlay", cfg_file)
        if "profile" in h:
            if h["profile"] not in VALID_PROFILES:
                raise ConfigError(cfg_file, "profile", f"must be one of {', '.join(VALID_PROFILES)}, got {h['profile']!r}")
            profile = h["profile"]
            origins["profile"] = str(cfg_file)

    env = os.environ.get(ENV_OVERLAY, "").strip()
    overlay_text: str | None
    source: Any
    if env:
        overlay_text, source = (None, None) if env.lower() == "none" else (env, ENV_OVERLAY)
        origins["overlay"] = f"env {ENV_OVERLAY}" + (" (none)" if overlay_text is None else "")
    elif file_overlay is not None:
        overlay_text, source = file_overlay, cfg_file
        origins["overlay"] = str(cfg_file)
    else:
        overlay_text, source = None, None

    if overlay_text is None:
        return HarnessConfig(None, profile, None, origins, tuple(warnings), cfg_file)

    root = Path(overlay_text).expanduser()
    if not root.is_dir():
        raise ConfigError(source, "overlay", f"not a directory: {root}")
    root = root.resolve()
    if not (root / "overlay.toml").is_file():
        raise ConfigError(source, "overlay", f"no overlay.toml in {root}")
    overlay = _load_overlay(root, warnings)
    return HarnessConfig(root, profile, overlay, origins, tuple(warnings), cfg_file)
