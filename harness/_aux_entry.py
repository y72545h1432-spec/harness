"""Punto de entrada ligero (solo biblioteca estándar) de los hooks auxiliares y la barra de estado.

Uso: `"{python}" -X utf8 -P -m harness._aux_entry <notification|permission_request|config_change|statusline>`
(C5, como `_hook_entry`); lee el JSON de stdin. Si algo falla responde lo seguro:
- `permission_request`: no aprueba nada (sale 0 sin salida: el aviso sale como siempre);
- `statusline`: una línea tenue con el error, para que no se confunda con «todo bien»;
- el resto: sale 0 sin salida.
Cada fallo deja una línea en `state_root/logs/hook_entry_failures.jsonl`.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parents[1])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

EVENTS = ("notification", "permission_request", "config_change", "statusline")


def _log_failure(event: str, exc: BaseException) -> None:
    import json
    import os
    import time

    try:
        env = os.environ.get("HARNESS_STATE_ROOT")
        if env:
            state = Path(env).expanduser()
        elif os.environ.get("LOCALAPPDATA"):
            state = Path(os.environ["LOCALAPPDATA"]) / "harness"
        else:
            state = Path.home() / ".local" / "share" / "harness"
        log = state / "logs" / "hook_entry_failures.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": time.time(), "runtime": "claude-code", "event": event, "blocked": False,
               "reason": f"{type(exc).__name__}: {exc}"[:300]}
        with log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass


def _read_stdin() -> str:
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return ""
        return sys.stdin.read()
    except Exception:  # noqa: BLE001
        return ""


def _run(argv: list[str]) -> int:
    event = argv[0] if argv else ""
    if event not in EVENTS:
        print(f"uso: _aux_entry.py <{'|'.join(EVENTS)}>", file=sys.stderr)
        return 0
    text = _read_stdin()
    try:
        if event == "statusline":
            from harness.observability.statusline import main

            return main(text)
        from harness.lifecycle.aux_hooks import run

        return run(event, text)
    except BaseException as exc:  # noqa: BLE001  (SyntaxError, ImportError y SystemExit incluidos)
        _log_failure(event, exc)
        if event == "statusline":
            try:
                print(f"\x1b[2mstatusline: {type(exc).__name__}\x1b[0m")
            except Exception:  # noqa: BLE001
                pass
        return 0


if __name__ == "__main__":
    raise SystemExit(_run(sys.argv[1:]))
