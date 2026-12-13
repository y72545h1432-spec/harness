"""Coordinación multisesión: locks con TTL y buzón tipado (Regla #25)."""

from __future__ import annotations

import ctypes
import json
import os
import re
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable


def _safe_key(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip()) or "default"


def _default_is_pid_alive(pid: int) -> bool:
    """Sin permiso para mirarlo cuenta como vivo: quitarle el lock a quien lo tiene es peor que esperar a que expire."""
    if pid <= 0:
        return False
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        ERROR_INVALID_PARAMETER = 87  # ese PID no existe
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong))
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return ctypes.get_last_error() != ERROR_INVALID_PARAMETER
        try:
            code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


@dataclass(frozen=True)
class LockInfo:
    """Lock exclusivo por recurso y alcance (project|global)."""

    resource: str
    scope: str
    owner_session: str
    pid: int
    acquired_at: float
    ttl_seconds: float
    last_heartbeat: float = 0.0


@dataclass(frozen=True)
class MailboxMessage:
    """Mensaje entre agentes: informa, nunca autoriza acciones irreversibles."""

    id: str
    sender: str
    recipient: str
    msg_type: str
    summary: str
    requires_ack: bool = False
    acked: bool = False
    can_authorize: bool = False
    created_at: float = 0.0
    ttl_seconds: float = 3600.0

    def __post_init__(self) -> None:
        if self.can_authorize:
            raise ValueError("A message between agents informs, it never authorizes")


class MultisesionStore:
    """Almacén local de locks y buzón para sesiones concurrentes."""

    def __init__(self, state_root: Path) -> None:
        self.base_dir = Path(state_root).resolve() / "multisession"
        self.locks_dir = self.base_dir / "locks"
        self.mailbox_path = self.base_dir / "mailbox.json"

    def _lock_path(self, resource: str, scope: str) -> Path:
        return self.locks_dir / f"{_safe_key(scope)}__{_safe_key(resource)}.json"

    def _read_lock(self, path: Path) -> LockInfo:
        data = json.loads(path.read_text(encoding="utf-8"))
        return LockInfo(
            resource=str(data["resource"]),
            scope=str(data["scope"]),
            owner_session=str(data["owner_session"]),
            pid=int(data["pid"]),
            acquired_at=float(data["acquired_at"]),
            ttl_seconds=float(data["ttl_seconds"]),
            last_heartbeat=float(data.get("last_heartbeat") or data["acquired_at"]),
        )

    def acquire_lock(
        self,
        resource: str,
        owner_session: str,
        *,
        scope: str = "project",
        ttl_seconds: float = 900.0,
        now: float | None = None,
        is_pid_alive: Callable[[int], bool] | None = None,
    ) -> tuple[bool, LockInfo]:
        ts = time.time() if now is None else now
        path = self._lock_path(resource, scope)
        self.locks_dir.mkdir(parents=True, exist_ok=True)
        alive_fn = is_pid_alive or _default_is_pid_alive

        if path.is_file():
            existing = self._read_lock(path)
            ref_ts = existing.last_heartbeat or existing.acquired_at
            expired = (ts - ref_ts) > existing.ttl_seconds
            dead = not alive_fn(existing.pid)
            if not expired and not dead and existing.owner_session != owner_session:
                return False, existing

        info = LockInfo(
            resource=resource,
            scope=scope,
            owner_session=owner_session,
            pid=os.getpid(),
            acquired_at=ts,
            ttl_seconds=ttl_seconds,
            last_heartbeat=ts,
        )
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(asdict(info), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True, info

    def heartbeat_lock(
        self,
        resource: str,
        owner_session: str,
        *,
        scope: str = "project",
        now: float | None = None,
    ) -> LockInfo | None:
        """Renueva el heartbeat del lock si pertenece a `owner_session`."""
        ts = time.time() if now is None else now
        path = self._lock_path(resource, scope)
        if not path.is_file():
            return None
        existing = self._read_lock(path)
        if existing.owner_session != owner_session:
            return None
        refreshed = LockInfo(
            resource=existing.resource,
            scope=existing.scope,
            owner_session=existing.owner_session,
            pid=existing.pid,
            acquired_at=existing.acquired_at,
            ttl_seconds=existing.ttl_seconds,
            last_heartbeat=ts,
        )
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(asdict(refreshed), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        return refreshed

    def purge_expired_locks(
        self,
        *,
        now: float | None = None,
        is_pid_alive: Callable[[int], bool] | None = None,
    ) -> list[str]:
        """Elimina locks expirados o con PID muerto y devuelve nombres purgados."""
        ts = time.time() if now is None else now
        alive_fn = is_pid_alive or _default_is_pid_alive
        if not self.locks_dir.is_dir():
            return []
        purged: list[str] = []
        for lock_file in sorted(self.locks_dir.glob("*.json")):
            if lock_file.name.startswith("."):
                continue
            existing = self._read_lock(lock_file)
            ref_ts = existing.last_heartbeat or existing.acquired_at
            if (ts - ref_ts) > existing.ttl_seconds or not alive_fn(existing.pid):
                lock_file.unlink()
                purged.append(f"{existing.scope}:{existing.resource}")
        return purged

    def release_lock(self, resource: str, owner_session: str, *, scope: str = "project") -> bool:
        path = self._lock_path(resource, scope)
        if not path.is_file():
            return False
        existing = self._read_lock(path)
        if existing.owner_session != owner_session:
            return False
        path.unlink()
        return True

    def _read_messages(self) -> list[dict]:
        if not self.mailbox_path.is_file():
            return []
        data = json.loads(self.mailbox_path.read_text(encoding="utf-8"))
        return list(data) if isinstance(data, list) else []

    def _write_messages(self, records: list[dict]) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.mailbox_path.with_name(f".{self.mailbox_path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.mailbox_path)

    def send_message(
        self,
        sender: str,
        recipient: str,
        msg_type: str,
        summary: str,
        *,
        requires_ack: bool = False,
        ttl_seconds: float = 3600.0,
        now: float | None = None,
    ) -> MailboxMessage:
        ts = time.time() if now is None else now
        msg = MailboxMessage(
            id=uuid.uuid4().hex[:12],
            sender=sender,
            recipient=recipient,
            msg_type=msg_type,
            summary=summary,
            requires_ack=requires_ack,
            acked=False,
            can_authorize=False,
            created_at=ts,
            ttl_seconds=ttl_seconds,
        )
        records = self._read_messages()
        rec = asdict(msg)
        rec["consumed"] = False
        records.append(rec)
        self._write_messages(records)
        return msg

    def _to_msg(self, rec: dict) -> MailboxMessage:
        return MailboxMessage(
            id=rec["id"],
            sender=rec["sender"],
            recipient=rec["recipient"],
            msg_type=rec["msg_type"],
            summary=rec["summary"],
            requires_ack=bool(rec.get("requires_ack", False)),
            acked=bool(rec.get("acked", False)),
            can_authorize=False,
            created_at=float(rec.get("created_at", 0.0)),
            ttl_seconds=float(rec.get("ttl_seconds", 3600.0)),
        )

    def peek_inbox(self, recipient: str) -> list[MailboxMessage]:
        return [
            self._to_msg(r)
            for r in self._read_messages()
            if r.get("recipient") == recipient and not r.get("consumed", False)
        ]

    def consume_inbox(self, recipient: str) -> list[MailboxMessage]:
        records = self._read_messages()
        delivered: list[MailboxMessage] = []
        changed = False
        for rec in records:
            if rec.get("recipient") == recipient and not rec.get("consumed", False):
                delivered.append(self._to_msg(rec))
                if not rec.get("requires_ack", False):
                    rec["consumed"] = True
                    changed = True
        if changed:
            self._write_messages(records)
        return delivered

    def ack_message(self, msg_id: str) -> bool:
        records = self._read_messages()
        for rec in records:
            if rec.get("id") == msg_id:
                rec["acked"] = True
                rec["consumed"] = True
                self._write_messages(records)
                return True
        return False

    def dead_letters(self, now: float | None = None) -> list[MailboxMessage]:
        ts = time.time() if now is None else now
        out: list[MailboxMessage] = []
        for rec in self._read_messages():
            if not rec.get("requires_ack", False) or rec.get("acked", False):
                continue
            created = float(rec.get("created_at", 0.0))
            ttl = float(rec.get("ttl_seconds", 3600.0))
            if (ts - created) > ttl:
                out.append(self._to_msg(rec))
        return out
