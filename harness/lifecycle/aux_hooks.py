"""Hooks auxiliares de Claude Code que no son guardas: sonido, aprobación de `rm -rf` temporal y bitácora de ConfigChange.

Solo biblioteca estándar (cada disparo es un proceso nuevo; ver `harness/_aux_entry.py`). Contrato común:

- Nunca revientan. `permission_request` falla cerrado: ante cualquier duda no responde y el aviso sale como siempre.
  Los demás eventos terminan en 0 sin salida.
- Cada disparo deja una fila en `<state_root>/logs/aux_hooks.jsonl` con evento, resultado, duración (ms) y
  `session_id`. Nunca el comando ni sus argumentos.

Eventos: `notification` (sonido solo en `permission_prompt`), `permission_request` (aprueba solo borrados recursivos
cuyo destino cae entero dentro de `%TEMP%`) y `config_change` (anota cada cambio de configuración y marca la superficie
ejecutable; solo anota, nunca bloquea).
"""

from __future__ import annotations

import hashlib
import fnmatch
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

EVENTS = ("notification", "permission_request", "config_change")


# ------------------------------------------------------------------ rutas y registro
def state_root() -> Path:
    """Misma resolución que `harness.execution.paths` (HARNESS_STATE_ROOT, LOCALAPPDATA), sin importar la capa."""
    env = os.environ.get("HARNESS_STATE_ROOT")
    if env:
        return Path(env).expanduser()
    if os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "harness"
    return Path.home() / ".local" / "share" / "harness"


def append_jsonl(path: Path, row: dict) -> bool:
    """Una línea JSON al final de `path`; False si no se pudo (registrar nunca cambia la decisión)."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return True
    except OSError:
        return False


def log_row(event: str, result: str, ms: float, session_id: str = "") -> None:
    append_jsonl(
        state_root() / "logs" / "aux_hooks.jsonl",
        {"ts": time.time(), "event": event, "result": result, "ms": round(ms, 2), "session_id": session_id or ""},
    )


# ------------------------------------------------------------------ notification
SOUND_TYPE = "permission_prompt"
SOUND_NAME = "Exclamation"


def _settings_path() -> str:
    return os.environ.get("HARNESS_NOTIFY_SETTINGS") or os.path.join(os.path.expanduser("~"), ".claude", "settings.json")


def notifications_off() -> bool:
    """Solo `false` explícito en los DOS ajustes apaga; ausente o ilegible = suena."""
    try:
        with open(_settings_path(), encoding="utf-8-sig") as fh:
            cfg = json.load(fh)
        return cfg.get("inputNeededNotifEnabled") is False and cfg.get("agentPushNotifEnabled") is False
    except Exception:  # noqa: BLE001
        return False


def handle_notification(data: dict) -> tuple[str, str]:
    """-> (resultado, texto stderr). Sale 0 aunque el sonido falle: no hay nada que bloquear."""
    kind = data.get("notification_type")
    if kind not in (None, SOUND_TYPE):
        return "skipped_other_type", f"notify: skipped {SOUND_TYPE}: not its type ({kind})"
    if notifications_off():
        return "skipped_off", f"notify: skipped {SOUND_TYPE}: turned off (both settings are false)"
    order = f"[System.Media.SystemSounds]::{SOUND_NAME}"
    order += " | Out-Null" if os.environ.get("HARNESS_NOTIFY_NO_SOUND") else ".Play()"
    try:
        proc = subprocess.run(["powershell", "-NoProfile", "-Command", order], timeout=15, check=False)
    except Exception as exc:  # noqa: BLE001
        return "sound_failed", f"notify: the sound of {SOUND_TYPE} failed: {type(exc).__name__}"
    if proc.returncode:
        return "sound_failed", f"notify: the sound of {SOUND_TYPE} failed (rc={proc.returncode})"
    return "sounded", f"notify: played {SOUND_TYPE} ({SOUND_NAME})"


# ------------------------------------------------------------------ permission_request: rm -rf dentro de %TEMP%
HOME = os.path.expanduser("~")
CLAUDE_SETTINGS = [os.path.join(HOME, ".claude", "settings.json"), os.path.join(HOME, ".claude", "settings.local.json")]
HARMLESS = {"cd", "mkdir", "ls", "echo", "pwd", "true", "set-location", "push-location", "pop-location",
            "new-item", "write-output", "test-path"}


def off_switch() -> Path:
    """Fichero centinela: si existe, el hook no aprueba nada (el aviso vuelve a salir siempre)."""
    return state_root() / "permission_temp_delete.off"


def temp_root() -> str:
    t = os.environ.get("TEMP") or os.environ.get("TMP") or os.path.join(HOME, "AppData", "Local", "Temp")
    return os.path.normcase(os.path.realpath(t))


def _split(cmd: str) -> list[str]:
    """Subcomandos separados por && || ; | y saltos de línea, respetando comillas."""
    out, cur, q, i = [], [], None, 0
    while i < len(cmd):
        c = cmd[i]
        if q:
            cur.append(c)
            if c == q:
                q = None
        elif c in "\"'":
            q = c
            cur.append(c)
        elif cmd.startswith("&&", i) or cmd.startswith("||", i):
            out.append("".join(cur))
            cur = []
            i += 1
        elif c in ";|\n\r":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    out.append("".join(cur))
    return [s.strip() for s in out if s.strip()]


def _tokens(s: str) -> list[str]:
    toks, cur, q, has = [], [], None, False
    for c in s:
        if q:
            if c == q:
                q = None
            else:
                cur.append(c)
        elif c in "\"'":
            q = c
            has = True
        elif c.isspace():
            if cur or has:
                toks.append("".join(cur))
                cur = []
                has = False
        else:
            cur.append(c)
    if q:
        raise ValueError("unclosed quotes")
    if cur or has:
        toks.append("".join(cur))
    return toks


_ASSIGN_SH = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.S)
_ASSIGN_PS = re.compile(r"^\$([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)$", re.S)
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1[^\n]*\n.*?\n\s*\2\s*(?=\n|$)", re.S)
_KEYWORDS = {"then", "do", "else", "elif", "{", "(", "!", "time", "command", "nohup"}


def _literal(v: str) -> str | None:
    """Valor de una asignación si es una cadena literal; con sustitución de comandos, comodines o espacios sueltos, None."""
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1].replace("$", "\0")  # entre comillas simples nada se expande: un $ literal no se resuelve
    quoted = len(v) >= 2 and v[0] == v[-1] == '"'
    if quoted:
        v = v[1:-1]
    if re.search(r"[`]|\$\(|[*?]", v) or (not quoted and re.search(r"\s", v)):
        return None
    return v


def _expand(t: str, vars_: dict) -> str | None:
    """Sustituye $VAR, ${VAR}, $env:VAR y %VAR%; si queda algo sin resolver devuelve None."""

    def rep(m):
        n = m.group(1) or m.group(2) or m.group(3)
        return vars_.get(n, vars_.get(n.upper(), "\0"))

    t = re.sub(r"\$env:([A-Za-z_][A-Za-z0-9_]*)|\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)", rep, t)
    t = re.sub(r"%([A-Za-z_][A-Za-z0-9_]*)%", lambda m: vars_.get(m.group(1).upper(), "\0"), t)
    if "\0" in t or "$" in t or "`" in t:
        return None
    return t


def _win_path(p: str) -> str:
    p = p.replace("\\", "/")
    m = re.match(r"^/([a-zA-Z])(/|$)(.*)", p)
    if m:
        p = f"{m.group(1)}:/{m.group(3)}"
    if p.startswith("~"):
        p = HOME + p[1:]
    return p


def _inside(target: str, cwd: str, root: str) -> bool:
    p = _win_path(target)
    if not p or ".." in p.replace("\\", "/").split("/"):
        return False
    glob = "*" in p or "?" in p
    if glob:
        head, tail = os.path.split(p)
        if ("*" in head or "?" in head) or not re.sub(r"[*?]", "", tail):
            return False  # comodín solo en el último tramo y con algo literal al lado
        p = head
    if not os.path.isabs(p):
        if not cwd:
            return False
        p = os.path.join(cwd, p)
    real = os.path.normcase(os.path.realpath(p))  # sigue enlaces y uniones: si el destino real sale de %TEMP%, no vale
    if glob:
        if real == root and fnmatch.fnmatchcase("claude", tail.lower()):
            return False
        return real == root or real.startswith(root + os.sep)
    if real in (root, os.path.join(root, "claude")):
        return False
    return real.startswith(root + os.sep)


def _has_unsafe_subcommand_syntax(sub: str) -> bool:
    """True si un subcomando lleva sustitución de comandos ($(...), `...`) o redirección (> / >>) fuera de comillas simples."""
    in_single = False
    i = 0
    n = len(sub)
    while i < n:
        ch = sub[i]
        if ch == "'":
            in_single = not in_single
            i += 1
            continue
        if in_single:
            i += 1
            continue
        if ch == "`":
            return True
        if ch == "$" and i + 1 < n and sub[i + 1] == "(":
            return True
        if ch == ">":
            # Permitir solo redirecciones benignas como 2>/dev/null, 2>&1, >/dev/null
            rest = sub[i:].lstrip(">").strip()
            if not (rest.startswith("/dev/null") or rest.startswith("&1") or rest.startswith("&2") or rest.startswith("$null")):
                return True
        i += 1
    return False


def _delete_targets(prog: str, args: list) -> list | None:
    """Objetivos si el subcomando es un borrado recursivo; None si no lo es."""
    p = prog.lower()
    if p in ("rm", "/usr/bin/rm"):
        recursive = any(re.match(r"^-[a-zA-Z]*[rR]", a) or a == "--recursive" for a in args)
        objs = [a for a in args if not a.startswith("-")]
        return objs if recursive else None
    if p in ("remove-item", "ri", "rd", "rmdir", "del", "erase"):
        if not any(a.lower().startswith("-r") or a.lower() == "/s" for a in args):
            return None
        objs, skip = [], False
        for a in args:
            if skip:
                skip = False
                if a.lower() not in ("$false", "$true"):
                    objs.append(a)
                continue
            if a.lower() in ("-path", "-literalpath"):
                skip = True
                continue
            if a.startswith("-") or a.startswith("/"):
                continue
            for part in a.split(","):
                part = part.strip()
                if part:
                    objs.append(part)
        return objs
    return None


def _load_rules() -> list[tuple[str, str]]:
    out = []
    for path in CLAUDE_SETTINGS:
        try:
            with open(path, encoding="utf-8-sig") as fh:
                perm = (json.load(fh) or {}).get("permissions") or {}
        except (OSError, ValueError):
            continue
        for kind in ("ask", "deny"):
            for r in perm.get(kind) or []:
                m = re.match(r"^(Bash|PowerShell)\((.*)\)$", r, re.S)
                if m:
                    out.append((m.group(1), m.group(2)))
    return out


def _hits_rule(tool: str, sub: str, rules: list | None) -> bool:
    if rules is None:
        rules = _load_rules()
    for t, pattern in rules:
        if t != tool:
            continue
        if pattern.endswith(":*"):
            pattern = pattern[:-2] + " *"
        rx = "^" + ".*".join(re.escape(x) for x in pattern.split("*")) + "$"
        if re.match(rx, sub, re.S) and not any(
            k in pattern for k in ("rm ", "Remove-Item", "ri ", "rd ", "rmdir", "del ")
        ):
            return True
    return False


def decide_temp_delete(entry: dict, root: str | None = None, rules: list | None = None) -> tuple[str | None, str]:
    """('allow', motivo) o (None, motivo). El motivo nunca cita el comando (es lo que se registra)."""
    root = root or temp_root()
    tool = entry.get("tool_name")
    if tool not in ("Bash", "PowerShell"):
        return None, "not a shell tool"
    cmd = str((entry.get("tool_input") or {}).get("command", ""))
    mode = entry.get("permission_mode") or ""
    cwd = entry.get("cwd") or ""
    if not cmd.strip():
        return None, "no command"
    vars_ = {k.upper(): v for k, v in os.environ.items()
             if k.upper() in ("TEMP", "TMP", "LOCALAPPDATA", "USERPROFILE", "HOME")}
    loop: dict[str, list[str]] = {}
    deleted = False
    cmd = _HEREDOC.sub(" ", cmd)  # el cuerpo de un heredoc es texto, no comandos
    for s in _split(cmd):
        m = _ASSIGN_SH.match(s) if not s.startswith("$") else _ASSIGN_PS.match(s)
        if m and " " not in s.split("=", 1)[0].strip().lstrip("$").strip():
            val = _literal(m.group(2))
            exp = _expand(val, vars_) if val is not None else None
            if exp is None:
                vars_.pop(m.group(1), None)
                vars_.pop(m.group(1).upper(), None)
            else:
                vars_[m.group(1)] = vars_[m.group(1).upper()] = exp
            continue
        try:
            toks = _tokens(s)
        except ValueError:
            return None, "unclosed quotes"
        while toks and (toks[0] in _KEYWORDS or toks[0].lstrip("({") == "" or _ASSIGN_SH.match(toks[0])):
            toks = toks[1:]
        if toks and toks[0].startswith("(") and len(toks[0]) > 1:
            toks[0] = toks[0].lstrip("(")
        if toks and toks[0] == "timeout" and len(toks) > 2:
            toks = toks[2:]
        if not toks or toks[0] in ("done", "fi", "}", ")"):
            continue
        prog = toks[0]
        if prog == "for" and len(toks) >= 3 and toks[2] == "in":
            vals = toks[3:]
            if vals and all(re.fullmatch(r"[A-Za-z0-9_.\-]+", v) for v in vals):
                loop[toks[1]] = vals
            else:
                vars_.pop(toks[1], None)
            continue
        if prog.lower() in ("cd", "set-location", "push-location", "pushd"):
            if len(toks) <= 1 or toks[-1] == "-":
                cwd = ""
            else:
                dest = _expand(toks[-1], vars_)
                cwd = os.path.join(cwd, _win_path(dest)) if dest else ""
            continue
        if prog.lower() in ("popd", "pop-location"):
            cwd = ""
            continue
        objs = _delete_targets(prog, toks[1:])
        if objs is not None:
            if not objs:
                return None, "a deletion without a target"
            for o in objs:
                used = [k for k in loop if re.search(r"\$\{?" + re.escape(k) + r"\b", o)]
                if len(used) > 1:
                    return None, "two loop variables in one target"
                variants = [dict(vars_)] if not used else [{**vars_, used[0]: v} for v in loop[used[0]]]
                for vv in variants:
                    e = _expand(o, vv)
                    if e is None or not _inside(e, cwd, root):
                        return None, "a target outside the temporary folder, or that cannot be resolved"
            deleted = True
            continue
        if _has_unsafe_subcommand_syntax(s):
            return None, "another subcommand uses command substitution or redirection"
        if _hits_rule(tool, s, rules):
            return None, "another subcommand matches an ask or deny rule"
        if mode != "bypassPermissions" and prog.lower() not in HARMLESS:
            return None, f"mode {mode or '?'}: another subcommand needs its own permission"
    if not deleted:
        return None, "not a recursive deletion"
    return "allow", "every deletion stays inside the temporary folder"


def handle_permission_request(data: dict) -> tuple[str, dict | None]:
    """-> (resultado, salida JSON o None). Cualquier fallo: sin respuesta (el aviso sale como siempre)."""
    try:
        if off_switch().exists():
            return "off_switch", None
        decision, reason = decide_temp_delete(data)
    except Exception as exc:  # noqa: BLE001  (falla cerrado)
        return f"error_{type(exc).__name__}", None
    if decision == "allow":
        return "allow", {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                                "decision": {"behavior": "allow"}}}
    return "ask", None


# ------------------------------------------------------------------ config_change: bitácora + superficie ejecutable
SKILL_MARKS = ('"hooks"', "PreToolUse", "SessionStart", "settings.json", "PostToolUse")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _mcp_reasons(d: dict) -> list[str]:
    reasons = []
    srv = d.get("mcpServers")
    if isinstance(srv, dict) and srv:
        for name, cfg in sorted(srv.items()):
            if not isinstance(cfg, dict):
                reasons.append(f"mcpServers[{name}] (its declaration is not valid)")
            elif cfg.get("command"):
                args = cfg.get("args") if isinstance(cfg.get("args"), list) else []
                reasons.append(f"mcpServers[{name}] starts: " + " ".join([str(cfg["command"])] + [str(a) for a in args])[:120])
            elif cfg.get("url"):
                reasons.append(f"mcpServers[{name}] talks to {str(cfg['url'])[:120]}")
            else:
                reasons.append(f"mcpServers[{name}] has no command or url")
    if d.get("enableAllProjectMcpServers") is True:
        reasons.append("enableAllProjectMcpServers=true (approves at once whatever a cloned repository brings)")
    return reasons


def executable_reasons(text: str) -> list[str]:
    """Qué hace de este fichero código y no preferencias. Se mira también el texto si el JSON no parsea."""
    reasons: list[str] = []
    try:
        d = json.loads(text)
    except ValueError:
        d = None
    if isinstance(d, dict):
        if d.get("hooks"):
            reasons.append("hooks")
        perm = d.get("permissions") or {}
        if isinstance(perm, dict) and perm.get("allow"):
            reasons.append("permissions.allow (%d)" % len(perm["allow"]))
        tasks = d.get("tasks")
        if isinstance(tasks, list):
            for t in tasks:
                if isinstance(t, dict) and (t.get("runOptions") or {}).get("runOn"):
                    reasons.append("task runOn=%s" % t["runOptions"]["runOn"])
        reasons.extend(_mcp_reasons(d))
    else:
        for key in ('"hooks"', '"permissions"', '"runOn"', '"mcpServers"', '"enableAllProjectMcpServers"'):
            if key in text:
                reasons.append("%s (the JSON cannot be read: it is searched as text)" % key.strip('"'))
    return reasons


def classify_config_change(event: dict, base: dict, text: str | None) -> tuple[str, list[str], bool]:
    """(veredicto, motivos, bloqueable): no-concluyente | inerte | sellado | ejecutable-sin-sellar."""
    source = event.get("source") or ""
    path = event.get("file_path") or ""
    blockable = source != "policy_settings"
    if not path:
        return "no-concluyente", ["the event has no file_path"], blockable
    if text is None:
        return "no-concluyente", ["the file could not be read"], blockable
    reasons = ([f"a skill with {m.strip(chr(34))}" for m in SKILL_MARKS if m in text]
               if source == "skills" else executable_reasons(text))
    if not reasons:
        return "inerte", [], blockable
    if base.get(path) == sha(text):
        return "sellado", reasons, blockable
    return "ejecutable-sin-sellar", reasons, blockable


def _read_text(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _last_sha(log: Path, file: str) -> str | None:
    """`sha` de la última fila de la bitácora para `file` (solo mira la cola del fichero)."""
    try:
        with log.open("rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 262144))
            lines = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("file") == file:
            return row.get("sha") or None
    return None


def _load_baseline(path: Path) -> tuple[dict, bool]:
    """(base, ilegible). Una base ilegible NO es una base vacía: con la segunda todo saldría sellado."""
    if not path.exists():
        return {}, False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return (data, False) if isinstance(data, dict) else ({}, True)
    except (ValueError, OSError):
        return {}, True


def handle_config_change(data: dict) -> str:
    """Anota el cambio en `<state_root>/logs/configchange.jsonl`; devuelve el veredicto. Nunca bloquea."""
    root = state_root()
    if (root / "configchange.off").exists():
        return "off_switch"
    base, base_broken = _load_baseline(root / "agent_config_baseline.json")
    path = data.get("file_path") or ""
    text = _read_text(path) if path else None
    verdict, reasons, blockable = classify_config_change(data, base, text)
    digest = sha(text) if text is not None else ""
    log = root / "logs" / "configchange.jsonl"
    append_jsonl(log, {
        "ts": time.time(),
        "session_id": data.get("session_id", ""),
        "source": data.get("source", ""),
        "file": path,
        "sha": digest,
        "duplicate": bool(digest and _last_sha(log, path) == digest),
        "verdict": verdict,
        "reasons": reasons,
        "blockable": blockable,
        "baseline_unreadable": base_broken,
        "mode": "warn",
    })
    return verdict


# ------------------------------------------------------------------ punto de entrada común
def run(event: str, stdin_text: str) -> int:
    """Ejecuta el evento, registra la fila y escribe la respuesta. Devuelve el código de salida."""
    t0 = time.perf_counter()
    try:
        data = json.loads(stdin_text) if stdin_text.strip() else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    session = str(data.get("session_id") or "")
    result, out = "error", None
    try:
        if event == "notification":
            result, text = handle_notification(data)
            sys.stderr.write(text + "\n")
        elif event == "permission_request":
            result, out = handle_permission_request(data)
        elif event == "config_change":
            result = handle_config_change(data)
        else:
            result = "unknown_event"
    except Exception as exc:  # noqa: BLE001
        result, out = f"error_{type(exc).__name__}", None
    log_row(event, result, (time.perf_counter() - t0) * 1000, session)
    if out is not None:
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()
    return 0
