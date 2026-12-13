"""Continuidad automática multi-agente por `(proyecto, rama)` en JSONL compartido."""

from __future__ import annotations

import json
import ntpath
import os
import re
import subprocess
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence

from harness.execution.checkpoint import (
    CheckpointStore,
    SessionCheckpoint,
    _safe_slug,
    resolve_project_branch,
)

_SECRET_SUBS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}"), "[REDACTED_ANTHROPIC]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GH_PAT]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._-]{12,}"), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "[REDACTED_JWT]"),
    # El bloque entero, no solo su cabecera; sin el cierre (texto cortado), las líneas de clave que la siguen.
    (re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"
        r"(?:(?s:.{0,20000}?)-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"
        r"|(?:\s+[A-Za-z-]+:[^\n]*(?=\n))*(?:\s+[A-Za-z0-9+/=]{40,})*)"
    ), "[REDACTED_PRIVATE_KEY]"),
)

_TRIVIAL_PROMPTS = frozenset(
    {"ok", "sí", "si", "hazlo", "dale", "continúa", "continua", "sigue", "listo", "ya",
     "yes", "yeah", "sure", "okay", "do it", "go on", "go ahead", "continue", "keep going", "proceed", "ready", "done"}
)
# Lo que llega por el canal del prompt sin ser un pedido de la persona: avisos del runtime, salidas de
# comandos, interrupciones y mensajes de otras sesiones (informan, no son el pedido; debate P6 y P7).
_RUNTIME_NOISE_PREFIXES = (
    "<task-notification>",
    "<system-reminder>",
    "<artifact-view-context",
    "<local-command",
    "<command-name>",
    "<command-message>",
    "<bash-stdout>",
    "<bash-stderr>",
    "<bash-input>",
    "<cross-session-message",
    "<system_message>",  # Antigravity lo inyecta por el canal del prompt (se compara en minúsculas)
    "[request interrupted",
    "request interrupted",
)
_VERIFY_PASS_PAT = re.compile(
    r"(?i)(?:\b[1-9]\d*\s+passed\b|\b0\s+failed\b)"
)
_VERIFY_FAIL_PAT = re.compile(
    r"(?i)(?:\b[1-9]\d*\s+failed\b|Traceback\s+\(most recent call last\)|AssertionError\b|SyntaxError\b|\bFAIL\b)"
)
_STOPWORDS = frozenset(
    {
        "de",
        "la",
        "el",
        "en",
        "y",
        "a",
        "que",
        "los",
        "las",
        "un",
        "una",
        "para",
        "con",
        "por",
        "del",
        "al",
        "se",
        "lo",
        "como",
        "sobre",
        "este",
        "esta",
        # inglés; ninguna es palabra con significado en español
        *("the of and to is are was were for with this that these those it its in on at by as from an be been or "
          "what which how do does about").split(),
    }
)


_LOCK_WAIT_S = 2.0  # cuánto espera un escritor al cerrojo antes de añadir sin él
_LOCK_STALE_S = 30.0  # un cerrojo más viejo es de un proceso muerto
_REPLACE_TRIES = 50


class _FileLock:
    """Cerrojo entre procesos con `O_CREAT | O_EXCL` y caducidad. `__enter__` devuelve si se consiguió."""

    def __init__(self, path: Path, wait: float | None = None) -> None:
        self.path = path
        self.held = False
        self.wait = _LOCK_WAIT_S if wait is None else wait  # el gancho Stop espera menos (cierres.py: 1 s)

    def __enter__(self) -> bool:
        deadline = time.monotonic() + self.wait
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, f"{os.getpid()} {time.time():.0f}".encode())
                finally:
                    os.close(fd)
                self.held = True
                return True
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > _LOCK_STALE_S:
                        self.path.unlink(missing_ok=True)
                        continue
                except OSError:
                    continue  # lo soltó entre el open y el stat
            except PermissionError:
                pass  # Windows: el fichero de cerrojo se está borrando en este instante
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.005)

    def __exit__(self, *exc: object) -> None:
        if self.held:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass
            self.held = False


FileLock = _FileLock  # nombre público: la telemetría lo reusa en vez de escribir otro cerrojo
REPLACE_TRIES = _REPLACE_TRIES


def is_non_interactive_session(env: "dict[str, str] | os._Environ[str] | None" = None) -> bool:
    """True si la sesion es no interactiva (`claude -p` / SDK): ahi el arnes ni inyecta ni escribe continuidad.

    Senal: `CLAUDE_CODE_ENTRYPOINT` que Claude Code fija al arrancar. Cuentan como no interactivas `sdk-cli`
    (`claude -p`), `sdk-py` y `sdk-ts` (SDK), es decir todo valor con prefijo `sdk-`; `cli` y `claude-desktop`
    (los de `owner_turns.INTERACTIVE_ENTRYPOINTS`) son interactivas. Valor ausente, vacio o desconocido se trata
    como interactiva para no romper lo de hoy. Motivo: corridas `-p` en serie
    desde el mismo cwd se contaminaban, una cito como hecho un lote inventado por la anterior."""
    src = os.environ if env is None else env
    return str(src.get("CLAUDE_CODE_ENTRYPOINT") or "").strip().lower().startswith("sdk-")


def _runtime_label(runtime: object) -> str:
    val = getattr(runtime, "value", None)
    return str(val) if val is not None else str(runtime)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def redact_known_secrets(text: str) -> str:
    """El texto con cada secreto de formato conocido cambiado por su marca; lo demás, espacios incluidos, igual."""
    for pat, repl in _SECRET_SUBS:
        text = pat.sub(repl, text)
    return text


def _redact_secrets(text: str) -> str:
    """Lo mismo en una sola línea, para los resúmenes."""
    return redact_known_secrets(" ".join((text or "").split()))


def _norm_tokens(text: str) -> list[str]:
    clean = (
        (text or "")
        .lower()
        .replace("á", "a")
        .replace("é", "e")
        .replace("í", "i")
        .replace("ó", "o")
        .replace("ú", "u")
        .replace("ü", "u")
    )
    toks = re.findall(r"[a-z0-9_.-]{2,}", clean)
    return [t for t in toks if t not in _STOPWORDS]


@dataclass(frozen=True)
class ContinuityEntry:
    """Registro atómico de actividad o cierre compartido entre sesiones y runtimes."""

    timestamp: str
    project: str
    branch: str
    runtime: str
    session_id: str
    kind: str
    summary: str
    files: tuple[str, ...] = ()
    status: str = ""
    transcript_path: str = ""

    @classmethod
    def from_dict(cls, raw: dict) -> ContinuityEntry:
        return cls(
            timestamp=str(raw.get("timestamp") or _utc_now_iso()),
            project=str(raw.get("project") or "general"),
            branch=str(raw.get("branch") or "main"),
            runtime=str(raw.get("runtime") or "unknown"),
            session_id=str(raw.get("session_id") or "default"),
            kind=str(raw.get("kind") or "note"),
            summary=str(raw.get("summary") or ""),
            files=tuple(str(f) for f in (raw.get("files") or ())),
            status=str(raw.get("status") or ""),
            transcript_path=str(raw.get("transcript_path") or ""),
        )


def _read_tail_transcript_summary(transcript_path: str, max_bytes: int = 16384) -> str:
    if not transcript_path or not transcript_path.strip():
        return ""
    p = Path(transcript_path)
    if not p.is_file():
        return ""
    try:
        size = p.stat().st_size
        with p.open("rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
            raw = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return ""

    for line in reversed(raw.splitlines()):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("{"):
            try:
                obj = json.loads(stripped)
                msg = obj.get("message") if isinstance(obj.get("message"), dict) else obj
                role = str(obj.get("type") or msg.get("role") or "")
                content = msg.get("content")
                if isinstance(content, str) and content.strip() and role in ("assistant", "model", ""):
                    return _redact_secrets(content)[:180]
                if isinstance(content, list):
                    texts = [
                        str(c.get("text") or "")
                        for c in content
                        if isinstance(c, dict) and c.get("type") == "text" and c.get("text")
                    ]
                    joined = " ".join(texts).strip()
                    if joined:
                        return _redact_secrets(joined)[:180]
            except Exception:  # noqa: BLE001
                continue
        else:
            return _redact_secrets(stripped)[:180]
    return ""


def _git_working_snapshot(cwd: str) -> tuple[list[str], str]:
    if not cwd or not Path(cwd).is_dir():
        return [], ""
    dirty: list[str] = []
    last_commit = ""
    try:
        st = subprocess.run(
            ["git", "-c", "core.quotepath=off", "-C", cwd, "status", "--short"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=1.5,
            check=False,
        )
        if st.returncode == 0 and st.stdout:
            for ln in st.stdout.splitlines()[:8]:
                part = ln.strip()
                if part:
                    dirty.append(part[:80])
        lg = subprocess.run(
            ["git", "-c", "core.quotepath=off", "-C", cwd, "log", "-1", "--oneline"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=1.5,
            check=False,
        )
        if lg.returncode == 0 and lg.stdout.strip():
            last_commit = _redact_secrets(lg.stdout.strip())[:100]
    except (OSError, subprocess.SubprocessError):
        pass
    return dirty, last_commit


class SessionContinuityStore:
    """Almacén episódico compartido entre Claude Code, Antigravity y otros runtimes."""

    def __init__(self, state_root: Path, *, max_entries_per_project: int = 80) -> None:
        self.base_dir = Path(state_root).resolve() / "continuity"
        self.max_entries_per_project = max(10, int(max_entries_per_project))

    def project_file(self, project: str) -> Path:
        return self.base_dir / f"{_safe_slug(project, 'general')}.jsonl"

    def _read_lines(self, path: Path) -> list[str]:
        for _ in range(_REPLACE_TRIES):
            try:
                return [ln for ln in path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
            except FileNotFoundError:
                return []
            except PermissionError:  # Windows: el compactador está reemplazando el fichero
                time.sleep(0.01)
        return []

    def _read_project_entries(self, project: str) -> list[ContinuityEntry]:
        """Las últimas `max_entries_per_project` entradas: el recorte se aplica al leer, no al escribir."""
        path = self.project_file(project)
        if not path.is_file():
            return []
        out: list[ContinuityEntry] = []
        for line in self._read_lines(path):
            try:
                out.append(ContinuityEntry.from_dict(json.loads(line)))
            except Exception:  # noqa: BLE001  (una línea a medio escribir por otro proceso se salta)
                continue
        return out[-self.max_entries_per_project :]

    def _append_entry(self, entry: ContinuityEntry) -> ContinuityEntry:
        """Añade UNA línea bajo cerrojo (debate P6).

        Antes se leía el fichero entero, se añadía y se reescribía: con varios escritores a la vez ganaba el
        último y se perdían las demás entradas. Ahora solo se añade; se compacta a `max_entries` cuando el
        fichero pasa de 2x. Si el cerrojo no se consigue a tiempo se añade igual (la entrada importa más que
        el orden) y no se compacta.
        """
        self.base_dir.mkdir(parents=True, exist_ok=True)
        path = self.project_file(entry.project)
        d = asdict(entry)
        d["files"] = list(entry.files)
        line = json.dumps(d, ensure_ascii=False) + "\n"
        with _FileLock(path.with_name(path.name + ".lock")) as locked:
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line)
            if locked:
                self._compact_if_needed(path)
        return entry

    def _compact_if_needed(self, path: Path) -> None:
        lines = self._read_lines(path)
        if len(lines) <= 2 * self.max_entries_per_project:
            return
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text("\n".join(lines[-self.max_entries_per_project :]) + "\n", encoding="utf-8")
        for _ in range(_REPLACE_TRIES):
            try:
                tmp.replace(path)
                return
            except PermissionError:  # Windows: un lector tiene el fichero abierto; se reintenta
                time.sleep(0.01)
        tmp.unlink(missing_ok=True)  # sin compactar no se pierde nada: se intenta en la próxima escritura

    def record_prompt(
        self,
        project: str,
        branch: str,
        runtime: str,
        session_id: str,
        prompt: str,
        *,
        transcript_path: str = "",
    ) -> ContinuityEntry | None:
        clean = _redact_secrets(prompt)
        low_stripped = clean.lstrip().lower()
        if (
            len(clean) <= 3
            or clean.rstrip(".!").lower() in _TRIVIAL_PROMPTS
            or low_stripped.startswith(_RUNTIME_NOISE_PREFIXES)
        ):
            return None
        return self._append_entry(
            ContinuityEntry(
                timestamp=_utc_now_iso(),
                project=project,
                branch=branch,
                runtime=_runtime_label(runtime),
                session_id=str(session_id or "default"),
                kind="prompt",
                summary=clean[:220],
                transcript_path=transcript_path,
            )
        )

    def record_edit(
        self,
        project: str,
        branch: str,
        runtime: str,
        session_id: str,
        file_path: str,
    ) -> ContinuityEntry | None:
        raw = str(file_path or "").strip()
        if not raw:
            return None
        short = ntpath.basename(raw.replace("/", "\\")) or raw
        entries = self._read_project_entries(project)
        if entries:
            last = entries[-1]
            if (
                last.kind == "edit"
                and last.session_id == str(session_id or "default")
                and short in last.files
            ):
                return None
        return self._append_entry(
            ContinuityEntry(
                timestamp=_utc_now_iso(),
                project=project,
                branch=branch,
                runtime=_runtime_label(runtime),
                session_id=str(session_id or "default"),
                kind="edit",
                summary=f"Edited {short}",
                files=(short,),
            )
        )

    def record_verify(
        self,
        project: str,
        branch: str,
        runtime: str,
        session_id: str,
        command: str,
        output: str,
    ) -> ContinuityEntry | None:
        out_text = output or ""
        if not out_text.strip():
            return None
        has_fail = bool(_VERIFY_FAIL_PAT.search(out_text))
        has_pass = bool(_VERIFY_PASS_PAT.search(out_text)) and not has_fail
        if not has_pass and not has_fail:
            return None
        status = "pass" if has_pass else "fail"
        cmd_clean = _redact_secrets(command)[:80]
        last_line = ""
        for ln in reversed(out_text.splitlines()):
            s = _redact_secrets(ln)
            if s:
                last_line = s[:80]
                break
        summary = f"{cmd_clean}: {last_line}".strip(": ")[:160]
        return self._append_entry(
            ContinuityEntry(
                timestamp=_utc_now_iso(),
                project=project,
                branch=branch,
                runtime=_runtime_label(runtime),
                session_id=str(session_id or "default"),
                kind="verify",
                summary=summary,
                status=status,
            )
        )

    def finalize_session(
        self,
        project: str,
        branch: str,
        runtime: str,
        session_id: str,
        *,
        cwd: str = "",
        transcript_path: str = "",
        checkpoint_store: CheckpointStore | None = None,
    ) -> ContinuityEntry | None:
        sid = str(session_id or "default")
        entries = self._read_project_entries(project)
        sess_entries = [e for e in entries if e.session_id == sid]

        prompts = [e.summary for e in sess_entries if e.kind == "prompt"]
        edited: list[str] = []
        for e in sess_entries:
            for f in e.files:
                if f not in edited:
                    edited.append(f)
        verifies = [e for e in sess_entries if e.kind == "verify"]

        dirty, last_commit = _git_working_snapshot(cwd)
        if not sess_entries and not dirty:
            return None

        parts: list[str] = []
        if prompts:
            parts.append(f"Asked: {prompts[-1][:120]}")
        else:
            tx = _read_tail_transcript_summary(transcript_path)
            if tx:
                parts.append(f"Ended: {tx[:120]}")
        if edited:
            parts.append(f"Files: {', '.join(edited[-5:])}")
        last_status = ""
        if verifies:
            last_v = verifies[-1]
            last_status = last_v.status
            parts.append(f"Verify={last_v.status} ({last_v.summary[:60]})")
        elif dirty:
            parts.append(f"Uncommitted: {len(dirty)}")
        if last_commit and not edited:
            parts.append(f"HEAD: {last_commit[:60]}")

        summary = " | ".join(parts) or f"Session closed in {project}@{branch}"
        saved_entry = self._append_entry(
            ContinuityEntry(
                timestamp=_utc_now_iso(),
                project=project,
                branch=branch,
                runtime=_runtime_label(runtime),
                session_id=sid,
                kind="checkpoint",
                summary=_redact_secrets(summary)[:260],
                files=tuple(edited[-6:]),
                status=last_status,
                transcript_path=transcript_path,
            )
        )

        if checkpoint_store is not None:
            next_step = (
                "Review the last failed checks before going on"
                if last_status == "fail"
                else (f"Review the uncommitted changes ({len(dirty)})" if dirty else "Continue with the next task")
            )
            checkpoint_store.save(
                SessionCheckpoint(
                    project=project,
                    branch=branch,
                    session_id=sid,
                    summary=saved_entry.summary,
                    next_step=next_step,
                    pending_tasks=tuple(dirty[:5]),
                )
            )
        return saved_entry

    def recent_entries(
        self,
        project: str,
        *,
        branch: str | None = None,
        limit: int = 10,
    ) -> list[ContinuityEntry]:
        all_entries = self._read_project_entries(project)
        if not all_entries:
            return []
        if branch:
            same_branch = [e for e in all_entries if e.branch == branch]
            if same_branch:
                return same_branch[-limit:]
        return all_entries[-limit:]

    def format_startup_brief(
        self,
        project: str,
        branch: str,
        *,
        current_session_id: str = "",
        max_tokens: int = 250,
    ) -> str:
        if max_tokens <= 0:
            return ""
        budget_chars = max(160, max_tokens * 4)
        entries = self.recent_entries(project, branch=branch, limit=30)
        if not entries:
            return ""

        grouped: dict[str, dict[str, object]] = {}
        order: list[str] = []
        for e in entries:
            if current_session_id and e.session_id == current_session_id:
                continue
            key = f"{e.runtime}:{e.session_id}"
            if key not in grouped:
                grouped[key] = {
                    "runtime": e.runtime,
                    "summary": "",
                    "files": [],
                    "status": "",
                    "ts": e.timestamp,
                }
                order.append(key)
            rec = grouped[key]
            rec["runtime"] = e.runtime
            rec["ts"] = e.timestamp
            if e.kind == "checkpoint":
                rec["summary"] = e.summary
            elif e.kind == "prompt" and not rec["summary"]:
                rec["summary"] = e.summary
            for f in e.files:
                flist = rec["files"]
                assert isinstance(flist, list)
                if f not in flist:
                    flist.append(f)
            if e.status:
                rec["status"] = e.status

        if not order:
            return ""

        recent_keys = order[-3:]
        header = f"[continuity {project}@{branch}] Log ({self.project_file(project)}):"
        lines: list[str] = [header]
        used = len(header)
        for key in reversed(recent_keys):
            rec = grouped[key]
            flist = rec["files"]
            files_txt = f" | files={','.join(flist[-4:])}" if flist else ""
            stat_txt = f" | verify={rec['status']}" if rec["status"] else ""
            line = f"- [{rec['runtime']}] {str(rec['summary'])[:150]}{files_txt}{stat_txt}"
            if used + 1 + len(line) > budget_chars:
                break
            lines.append(line)
            used += 1 + len(line)
        return "\n".join(lines) if len(lines) > 1 else ""

    def search(
        self,
        query: str,
        *,
        project: str | None = None,
        exclude_session_id: str = "",
        limit: int = 5,
    ) -> list[tuple[ContinuityEntry, float]]:
        q_tokens = _norm_tokens(query)
        if not q_tokens or not self.base_dir.is_dir():
            return []

        files: Sequence[Path]
        if project:
            pf = self.project_file(project)
            files = [pf] if pf.is_file() else []
        else:
            files = sorted(self.base_dir.glob("*.jsonl"))

        scored: list[tuple[ContinuityEntry, float]] = []
        for fpath in files:
            proj_name = fpath.stem
            for idx, entry in enumerate(self._read_project_entries(proj_name)):
                if exclude_session_id and entry.session_id == exclude_session_id:
                    continue
                hay = _norm_tokens(f"{entry.summary} {' '.join(entry.files)} {entry.runtime}")
                if not hay:
                    continue
                hay_set = set(hay)
                hits = sum(1 for t in q_tokens if t in hay_set)
                if hits == 0:
                    continue
                score = float(hits * 2) + (1.0 if entry.kind == "checkpoint" else 0.0) + (idx * 0.001)
                scored.append((entry, score))

        scored.sort(key=lambda pair: (-pair[1], pair[0].timestamp))
        return scored[:limit]

    @staticmethod
    def format_cross_session_hits(
        hits: Sequence[tuple[ContinuityEntry, float]],
        *,
        max_tokens: int = 110,
    ) -> str:
        if not hits or max_tokens <= 0:
            return ""
        budget_chars = max(100, max_tokens * 4)
        lines: list[str] = ["[earlier-sessions]"]
        used = len(lines[0])
        for entry, _score in hits:
            files_txt = f" ({','.join(entry.files[:3])})" if entry.files else ""
            item = f"- [{entry.runtime}@{entry.project}] {entry.summary[:140]}{files_txt}"
            if used + 1 + len(item) > budget_chars:
                break
            lines.append(item)
            used += 1 + len(item)
        return "\n".join(lines) if len(lines) > 1 else ""
