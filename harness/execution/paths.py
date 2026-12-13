"""Resolución y validación de las 4 fronteras físicas del arnés."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from harness.execution.config import load_config


def _default_state_root() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "harness"
    return Path.home() / ".local" / "share" / "harness"


def default_state_root() -> Path:
    """`HARNESS_STATE_ROOT` o el de la máquina, sin leer la config ni resolver el resto de las rutas."""
    env = os.environ.get("HARNESS_STATE_ROOT")
    return Path(env).expanduser().resolve() if env else _default_state_root().resolve()


def default_data_root() -> Path:
    env = os.environ.get("HARNESS_DATA_ROOT")
    return Path(env).expanduser().resolve() if env else (Path.home() / "harness-data").resolve()


def _is_relative_to(child: Path, parent: Path) -> bool:
    """Contención con `Path.resolve()` (sigue enlaces y uniones) y `os.path.normcase`."""
    c = Path(os.path.normcase(str(child.resolve())))
    p = Path(os.path.normcase(str(parent.resolve())))
    try:
        c.relative_to(p)
        return True
    except ValueError:
        return False


def code_root_of_package() -> Path:
    """`code_root` del checkout que contiene este paquete (sin leer config ni entorno)."""
    return Path(__file__).resolve().parents[2]


def core_adapters_dir(code_root: Path) -> Path:
    """Directorio de adaptadores del núcleo. Para quien solo tiene `code_root` (sin config ni `HarnessPaths`)."""
    return Path(code_root) / "adapters"


def core_drivers_dir(code_root: Path) -> Path:
    """Drivers de runtime del núcleo (`<adapters>/drivers`)."""
    return core_adapters_dir(code_root) / "drivers"


@dataclass(frozen=True)
class HarnessPaths:
    """Rutas canónicas de las 4 fronteras físicas del arnés."""

    code_root: Path
    state_root: Path
    memory_root: Path
    data_root: Path
    overlay_root: Path | None = None
    profile: str = "general"

    def outputs_cache_dir(self) -> Path:
        return self.state_root / "cache" / "outputs"

    def sandboxes_dir(self) -> Path:
        return self.state_root / "sandboxes"

    def logs_dir(self) -> Path:
        return self.state_root / "logs"

    def sim_file(self) -> Path:
        return self.memory_root / "sim" / "entries.jsonl"

    def decision_layers(self) -> list[tuple[str, Path]]:
        layers = [("base", self.code_root / "policy" / "decisions.json")]
        if self.overlay_root is not None:
            layers.append(("overlay", self.overlay_root / "policy" / "decisions.json"))
        return layers

    def base_ledger(self) -> Path:
        """Ruta del ledger de la capa `base`: solo para escribir con `decide --layer base`.

        Ningún lector la usa: se lee siempre por capas (`decision_layers()`, `LayeredDecisionStore`, C3)."""
        return dict(self.decision_layers())["base"]

    def compiled_dir(self) -> Path:
        base = self.overlay_root if self.overlay_root is not None else self.state_root
        return base / "compiled"

    def agents_md_out(self) -> Path:
        return self.compiled_dir() / "AGENTS.md"

    def adapter_dirs(self) -> list[Path]:
        dirs = [core_adapters_dir(self.code_root)]
        if self.overlay_root is not None and (self.overlay_root / "adapters").is_dir():
            dirs.append(self.overlay_root / "adapters")
        return dirs

    def adapter_file(self, rel: str) -> Path:
        """Fuente `rel` de adaptadores: la de la capa si la tiene, si no la del núcleo (exista o no). Las reglas
        del dueño (`claude-code.md`, `antigravity.md`) viven en la capa (C9)."""
        for d in reversed(self.adapter_dirs()):
            if (d / rel).is_file():
                return d / rel
        return self.adapter_dirs()[0] / rel

    def validate_isolation(self) -> list[str]:
        """Devuelve errores si un directorio mutable o la capa vive dentro de `code_root`."""
        errors: list[str] = []
        for label, path in (
            ("state_root", self.state_root),
            ("memory_root", self.memory_root),
            ("data_root", self.data_root),
            ("overlay", self.overlay_root),
        ):
            if path is None:
                continue
            if _is_relative_to(path, self.code_root):
                errors.append(
                    f"{label} ({path}) cannot live inside code_root ({self.code_root})"
                )
        return errors


def resolve_paths(code_root: Path | None = None) -> HarnessPaths:
    """Resuelve las 4 fronteras respetando variables de entorno si están definidas."""
    resolved_code = (
        Path(code_root).resolve()
        if code_root is not None
        else code_root_of_package()
    )
    memory_env = os.environ.get("HARNESS_MEMORY_ROOT")
    memory_root = (
        Path(memory_env).expanduser().resolve()
        if memory_env
        else (Path.home() / "harness-memory").resolve()
    )
    cfg = load_config()  # un ConfigError sube: el llamador decide
    return HarnessPaths(
        code_root=resolved_code,
        overlay_root=cfg.overlay_root,
        profile=cfg.profile,
        state_root=default_state_root(),
        memory_root=memory_root,
        data_root=default_data_root(),
    )
