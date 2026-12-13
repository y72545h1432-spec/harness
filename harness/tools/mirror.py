"""Espejo local del repo `harness` (U23, J1): copia `git clone --mirror` en la frontera de datos."""

from __future__ import annotations

import subprocess
from pathlib import Path


class MirrorError(RuntimeError):
    """Git falló al crear o actualizar el espejo."""


def mirror_path(data_root: Path) -> Path:
    return Path(data_root) / "harness.git"


def _git(*args: str, cwd: Path | None = None) -> str:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise MirrorError(f"could not run git: {exc}") from exc
    if proc.returncode != 0:
        raise MirrorError(f"git {' '.join(args)} failed (rc={proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout


def git_common_dir(code_root: Path) -> Path:
    """Repo git común del `code_root` (igual desde un worktree)."""
    out = _git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=Path(code_root)).strip()
    return Path(out)


def branch_heads(git_dir: Path) -> dict[str, str]:
    """`{refs/heads/<rama>: sha}` de un repo git (normal o bare)."""
    out = _git("--git-dir", str(git_dir), "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads")
    heads: dict[str, str] = {}
    for line in out.splitlines():
        ref, _, sha = line.partition(" ")
        if ref and sha:
            heads[ref] = sha
    return heads


def mirror_drift(source_git_dir: Path, mirror: Path) -> list[str]:
    """Refs de `refs/heads/*` del origen cuyo sha falta o difiere en el espejo."""
    src = branch_heads(source_git_dir)
    dst = branch_heads(mirror)
    return sorted(ref for ref, sha in src.items() if dst.get(ref) != sha)


def sync_mirror(source_git_dir: Path, mirror: Path) -> dict:
    """Crea (`clone --mirror`) o actualiza (`remote update --prune`) el espejo. Falla cerrado."""
    source_git_dir = Path(source_git_dir)
    mirror = Path(mirror)
    if mirror.exists():
        _git("-C", str(mirror), "remote", "update", "--prune")
        action = "updated"
    else:
        mirror.parent.mkdir(parents=True, exist_ok=True)
        _git("clone", "--mirror", str(source_git_dir), str(mirror))
        action = "created"
    drift = mirror_drift(source_git_dir, mirror)
    return {
        "action": action,
        "mirror": str(mirror),
        "source": str(source_git_dir),
        "branches": len(branch_heads(mirror)),
        "in_sync": not drift,
        "drift": drift,
    }
