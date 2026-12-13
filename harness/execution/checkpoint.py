"""Checkpoints atómicos aislados por (proyecto, rama)."""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path


def resolve_project_branch(cwd: str | Path) -> tuple[str, str]:
    """Resuelve `(proyecto, rama)` para aislar checkpoints; cae a `main` fuera de git."""
    base = Path(cwd).resolve() if str(cwd).strip() else Path.cwd().resolve()
    project = _safe_slug(base.name, "general")
    branch = "main"
    try:
        proc = subprocess.run(
            ["git", "-C", str(base), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2,
            check=False,
        )
        out = (proc.stdout or "").strip()
        if proc.returncode == 0 and out and out != "HEAD":
            branch = _safe_slug(out, "main")
    except (OSError, subprocess.SubprocessError):
        branch = "main"
    return project, branch


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_slug(value: str, default: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip())
    return cleaned or default


@dataclass(frozen=True)
class SessionCheckpoint:
    """Estado estructurado por proyecto y rama para reanudar sin mezcla entre tareas."""

    project: str
    branch: str
    session_id: str
    summary: str
    next_step: str
    pending_tasks: tuple[str, ...] = ()
    updated_at: str = field(default_factory=_utc_now_iso)


class CheckpointStore:
    """Persistencia atómica en JSON de checkpoints por (proyecto, rama)."""

    def __init__(self, state_root: Path) -> None:
        self.checkpoints_dir = Path(state_root).resolve() / "checkpoints"

    def _path_for(self, project: str, branch: str) -> Path:
        p_slug = _safe_slug(project, "general")
        b_slug = _safe_slug(branch, "main")
        return self.checkpoints_dir / f"{p_slug}__{b_slug}.json"

    def save(self, cp: SessionCheckpoint, *, isolated: bool = False) -> Path | None:
        if isolated:
            return None
        target = self._path_for(cp.project, cp.branch)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = asdict(cp)
        payload["pending_tasks"] = list(cp.pending_tasks)
        tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(target)
        return target

    def load(
        self,
        project: str,
        branch: str,
        *,
        isolated: bool = False,
    ) -> SessionCheckpoint | None:
        if isolated:
            return None
        target = self._path_for(project, branch)
        if not target.is_file():
            return None
        data = json.loads(target.read_text(encoding="utf-8"))
        return SessionCheckpoint(
            project=str(data["project"]),
            branch=str(data["branch"]),
            session_id=str(data["session_id"]),
            summary=str(data["summary"]),
            next_step=str(data["next_step"]),
            pending_tasks=tuple(data.get("pending_tasks") or ()),
            updated_at=str(data.get("updated_at") or ""),
        )

    def clear(self, project: str, branch: str) -> bool:
        target = self._path_for(project, branch)
        if target.is_file():
            target.unlink()
            return True
        return False
