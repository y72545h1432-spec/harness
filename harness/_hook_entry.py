"""Punto de entrada ligero de los hooks de runtimes externos: `"{python}" -X utf8 -P -m harness._hook_entry` (C5).

Corre el `harness` que importe ese intérprete (`doctor` `hook_import_target` lo comprueba); `-P` impide que un
`harness/` de la carpeta actual lo sustituya. Por ruta de fichero sigue funcionando (pruebas).

U2 (SPEC §0.5): nada de lo que pase antes de decidir puede dejar pasar una herramienta. Si el `import` del
arnés o `main` revientan, este fichero responde solo con la biblioteca estándar: PreToolUse (o cualquier
evento que el driver mapee a PreTool, o que no sepa resolver) deniega con la plantilla `deny` del driver; los
demás eventos dejan pasar con aviso en stderr y una línea en `state_root/logs/hook_entry_failures.jsonl`.

Y nada de lo que se atasque tampoco: pasados `BUDGET_S` sin decidir, el propio hook niega. Si esperara a que el runtime
lo corte, Antigravity dejaría pasar la llamada, y Claude Code también antes de la 2.1.295.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parents[1])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# Muy por debajo del `timeout` de cada plantilla de `adapters/` (lo comprueba `test_hook_budget.py`).
BUDGET_S = 20.0
_BUDGET_REASON = (
    "[harness] the guards did not finish in time, so this call is blocked. Split the command into smaller ones and try again"
)

_CLAUDE_DENY = {
    "hookSpecificOutput": {
        "hookEventName": "{event}",
        "permissionDecision": "deny",
        "permissionDecisionReason": "{reason}",
    }
}


def _render(node, reason: str, event: str):
    if isinstance(node, str):
        return node.replace("{reason}", reason).replace("{event}", event)
    if isinstance(node, dict):
        return {k: _render(v, reason, event) for k, v in node.items()}
    if isinstance(node, list):
        return [_render(v, reason, event) for v in node]
    return node


def _load_driver(runtime: str):
    """Lee el driver JSON a mano (sin importar nada del arnés). None si no se puede."""
    import json

    drivers = Path(_REPO_ROOT) / "adapters" / "drivers"
    try:
        for f in sorted(drivers.glob("*.json")):
            spec = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(spec, dict) and (
                spec.get("driver_id") == runtime or runtime in (spec.get("aliases") or [])
            ):
                return spec
    except Exception:  # noqa: BLE001
        return None
    return None


def _log_failure(runtime: str, event: str, reason: str, blocked: bool) -> None:
    import json
    import os
    import time

    try:
        state_env = os.environ.get("HARNESS_STATE_ROOT")
        if state_env:
            state = Path(state_env).expanduser()
        elif os.environ.get("LOCALAPPDATA"):
            state = Path(os.environ["LOCALAPPDATA"]) / "harness"
        else:
            state = Path.home() / ".local" / "share" / "harness"
        log = state / "logs" / "hook_entry_failures.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": time.time(), "runtime": runtime, "event": event, "blocked": blocked, "reason": reason}
        with log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001  (registrar nunca puede cambiar la decisión)
        pass


def _is_blocking(driver, event: str) -> bool:
    if driver is None:
        return "pretool" in event.lower()
    mapped = (driver.get("event_map") or {}).get(event)
    return mapped is None or mapped == "PreTool"  # evento desconocido: igual que `_hook_failure`


def _denial(driver, event: str, reason: str) -> tuple[str, int]:
    """(lo que va por stdout, código de salida) para negar, con la plantilla del driver."""
    import json

    tmpl = (driver or {}).get("response_template") or {}
    answer = json.dumps(_render(tmpl.get("deny") or _CLAUDE_DENY, reason, event), ensure_ascii=False)
    try:
        return answer, int((tmpl.get("exit_codes") or {}).get("deny", 2))
    except (TypeError, ValueError):
        return answer, 2


def _fail(argv: list[str], exc: BaseException) -> int:
    import json

    runtime = argv[1] if len(argv) > 1 and argv[0] == "hook" else ""
    event = argv[2] if len(argv) > 2 and argv[0] == "hook" else ""
    reason = (f"hook: the harness could not load, or failed before it could decide ({type(exc).__name__}: {exc}). "
              "Run `harness doctor` from your terminal")[:300]
    try:
        sys.stdin.read()
    except Exception:  # noqa: BLE001
        pass
    driver = _load_driver(runtime)
    blocking = _is_blocking(driver, event)
    _log_failure(runtime, event, reason, blocking)
    if not blocking:
        print(f"[harness] warning: {reason}; the event {event} goes on without guards", file=sys.stderr)
        return 0
    print(f"[harness] blocked: {reason}", file=sys.stderr)
    answer, code = _denial(driver, event, reason)
    print(answer)
    return code


def _run(argv: list[str]) -> int:
    try:
        from harness.hook_cli import main
    except Exception as exc:  # noqa: BLE001  (SyntaxError e ImportError incluidos)
        return _fail(argv, exc)
    try:
        return main(argv)
    except Exception as exc:  # noqa: BLE001  (SystemExit sigue su curso: es la salida normal de argparse)
        return _fail(argv, exc)


def _arm_windows(texts: dict[int, bytes], code: int):
    """Dos temporizadores del sistema, que corren aunque un patrón atascado no suelte el intérprete: uno vacía la negativa
    (`texts`, por descriptor), escrita de antemano en un `FILE*` sin vaciar, y el otro acaba el proceso. Devuelve cómo
    desarmarlos."""
    import ctypes
    import os
    import time

    crt, kernel = ctypes.CDLL("ucrtbase"), ctypes.WinDLL("kernel32")
    pointer = ctypes.c_void_p
    crt._fdopen.restype = pointer
    crt._fdopen.argtypes = [ctypes.c_int, ctypes.c_char_p]
    crt.setvbuf.argtypes = [pointer, pointer, ctypes.c_int, ctypes.c_size_t]
    crt.fputs.argtypes = [ctypes.c_char_p, pointer]
    kernel.CreateTimerQueueTimer.argtypes = [pointer, pointer, pointer, pointer, *[ctypes.c_ulong] * 3]
    kernel.DeleteTimerQueueTimer.argtypes = [pointer, pointer, pointer]
    copies: list[int] = []
    timers: list[ctypes.c_void_p] = []
    late = time.monotonic() + BUDGET_S - 0.1

    def disarm() -> None:
        for timer in timers:
            kernel.DeleteTimerQueueTimer(None, timer, pointer(-1))  # espera si ya estaba corriendo
        if time.monotonic() >= late:  # la negativa ya salió, o casi: dos respuestas seguidas no las lee ningún runtime
            crt.fflush(None)
            os._exit(code)
        with open(os.devnull, "wb") as nul:  # al salir, la biblioteca de C vacía sus `FILE*`: que no llegue a nadie
            for copy in copies:
                os.dup2(nul.fileno(), copy)

    try:
        for fd, text in texts.items():
            copies.append(os.dup(fd))
            stream = crt._fdopen(copies[-1], b"wb")  # con el búfer justo, `setvbuf` lo recorta y escribe ya
            if not stream or crt.setvbuf(stream, None, 0, 2 * len(text) + 2) or crt.fputs(text, stream) < 0:
                raise OSError("ucrtbase")
        for wait, action, arg in ((BUDGET_S, crt.fflush, None), (BUDGET_S + 0.5, kernel.ExitProcess, code)):
            timer = pointer()
            if not kernel.CreateTimerQueueTimer(ctypes.byref(timer), None, ctypes.cast(action, pointer), arg,
                                                int(wait * 1000), 0, 8):  # WT_EXECUTEONLYONCE
                raise ctypes.WinError()
            timers.append(timer)
    except OSError:
        disarm()
        raise
    return disarm


def _fork_posix(texts: dict[int, bytes], code: int) -> None:
    """Vuelve en un proceso hijo, que hace el trabajo. El padre guarda lo que el hijo escribe y es el único que contesta: lo
    del hijo si acabó a tiempo, o la negativa, y entonces lo mata. No usa alarmas propias: una tardía lo mataría a él."""
    import os
    import select
    import signal
    import time

    deadline = time.monotonic() + BUDGET_S
    pipes = {fd: os.pipe() for fd in texts}
    alive = os.pipe()  # se cierra cuando el hijo acaba; las otras no, si un proceso suyo las heredó
    child = os.fork()
    if not child:
        signal.alarm(int(BUDGET_S) + 5)  # que no sobreviva si matan al padre
        for fd, (read, write) in pipes.items():
            os.dup2(write, fd)
            os.close(read)
            os.close(write)
        os.close(alive[0])
        return

    for _, write in (*pipes.values(), alive):
        os.close(write)
    sources = {read: fd for fd, (read, _) in pipes.items()}
    written = dict.fromkeys(texts, b"")
    status = None

    def take(wait: float) -> list[int]:
        ready = select.select([*sources, alive[0]], [], [], wait)[0]
        for read in [r for r in ready if r in sources]:
            chunk = os.read(read, 65_536)
            written[sources[read]] += chunk
            if not chunk:
                del sources[read]
        return ready

    while (left := deadline - time.monotonic()) > 0:
        if alive[0] in take(left):
            while any(read in sources for read in take(0)):  # lo que quedó escrito al salir
                pass
            status = os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])
            break
    else:
        os.kill(child, signal.SIGKILL)
        os.waitpid(child, 0)
    if status is None or status < 0:  # no acabó, o lo mató una señal
        written, status = texts, code
    for fd, text in written.items():
        try:
            while text:
                text = text[os.write(fd, text):]
        except OSError:  # quien lo lanzó ya no lee
            pass
    os._exit(status)


def _run_with_budget(argv: list[str]) -> int:
    """`_run`, con una negativa preparada por si no acaba a tiempo cuando el evento puede bloquear."""
    event = argv[2] if len(argv) > 2 else ""
    disarm = None
    try:
        driver = _load_driver(argv[1] if len(argv) > 1 else "")
        if _is_blocking(driver, event):
            answer, code = _denial(driver, event, _BUDGET_REASON)
            texts = {1: f"{answer}\n".encode(), 2: f"{_BUDGET_REASON}\n".encode()}
            disarm = (_arm_windows if sys.platform == "win32" else _fork_posix)(texts, code)
    except Exception as exc:  # noqa: BLE001  (sin temporizador, las guardas deciden igual; el runtime pone el suyo)
        _log_failure(argv[1] if len(argv) > 1 else "", event, f"hook budget not armed: {type(exc).__name__}: {exc}"[:300], False)
    try:
        return _run(argv)
    finally:
        if disarm is not None:
            disarm()


if __name__ == "__main__":
    raise SystemExit(_run_with_budget(["hook", *sys.argv[1:]]))
