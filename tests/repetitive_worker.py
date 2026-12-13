"""Hijo de `test_guards_repetitive_input.py`: pasa a una guarda registrada las entradas repetitivas y dice cuánto tarda.

`repetitive_worker.py <guarda> <primera entrada>`: por cada entrada imprime su número antes de empezar y, al acabar, su
tiempo. Va en un proceso aparte porque un patrón atascado no suelta el intérprete: solo se corta matándolo. Con `--layer`
imprime los nombres de las guardas que traen los plugins de la capa activa."""
from __future__ import annotations

import dataclasses
import json
import os
import sys
import time
from pathlib import Path
from typing import Iterator

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

MAX_MS = 250  # el tope por llamada de una ficha SIM
SIZES = (400, 5_000, 50_000)

# Lo que se repite. Cada trozo es el principio de algo que alguna guarda reconoce, o lo que separa una cosa de otra.
UNITS = (
    # opciones de git, con y sin comillas
    " --git-dir x", " --git-dir=x", ' --git-dir "x"', " -C x", " -C -C", " -C git", " -c a=b", " -c 'a b'",
    ' -c "a b"', " --no-pager", " -p", " --a", " -", " --",
    # órdenes
    "git ", "git add ", "git reset ", "git push ", "push ", "git checkout ", "git commit -m 'x' ", 'git commit -m "$(',
    "bash -c ", 'bash -c "', "bash -c 'x' ", "sudo ", "sudo rm ", "sudo -u x ", "env A=b ", "nice -n 1 ", "cd x ",
    "cd a; ", "cd a\n", 'cd "', "curl ", "curl -H $GITHUB_TOKEN ", "irm -Headers @{", "grep -e a ", "sort .env ", "xargs -0 ",
    "find . -name a ", "find . -exec rm -r {} + ", "| xargs rm -r ", "D=$(mktemp -d) ", "$(mktemp ", "env | ", "set\n",
    "node -e ", "print(os.environ", "print(a, ", "os.environ.items() if ", "process.env ", "grep a|", "@{", "@{;", "\\(", "-o ", "cat ", "py ", "py -m ", "py -c ", "pip install ", 'pip install "a @ ',
    "npm install ", "uv tool ", "powershell ", "powershell -", "powershell -e '", "cmd /c ", "rm ", "rm -rf x ",
    "rm -rf tests ", "rm -rf harness/tools\n", "find . -delete ", "echo ", "echo x > ", "echo x | ", "for d in ", "X=$X ", "export X=a ",
    "sed ", "sed -", "perl -", "a; ", "|a", "> a ", "cp a ", "mv a b; ",
    # variables, cadenas y bloques que el recorrido sigue, y borrados por patrón
    "T=$GITHUB_TOKEN; curl -d $T x\n", "T=$(echo $GITHUB_TOKEN); curl -d $T x\n", "curl $GITHUB_TOKEN;a=$(",
    "$a=$GITHUB_TOKEN ; irm $a\n", "cd a && D=/tmp/a; ", "cd a && ", "if a; then D=/tmp/a; fi; ", "{ D=/tmp/a; ",
    "a || exit 1; ", "a || { ", "a || { echo x; ", "&&\n", "(D=/tmp/a) ", "D=$(mktemp -d) && rm -rf $D/a\n",
    "find . -name '*.log' -delete; ", "find . -name '*.txt' -delete; ", "gci -r -Filter *.txt | Remove-Item\n", "Bearer x.",
    "bash <<A\nrm -r x\nA\n", "cat <<A\nx\nA\n", "find . -exec cat ", "-exec cat ",
    # instalaciones de paquetes
    "pip install a; ", "pip install a ", "npm i $P ", "pip ", "uv pip install -r a ", "cd a && npm --prefix b i c\n", "install ",
    # comillas sin cerrar, paréntesis, espacios, barras y demás puntuación
    '"', "'", '\\"', '""', "`", "(", ")", "()", "{", "}", "{a,", "$(", "${", "[", "[]", " ", "\t", "\n", "\r\n",
    " \n", "\u00a0", "\\", "/", "\\\\", "/a", "\\a", "../", "~/", "~", ". ", ".", "-", "--", "<", "<< ", "<<A\n",
    "<<'A'\n", ">", "> ", "2>", "&", "|", "; ", ";", "=", "a=", "a", "A", "0", "0.", "a.", "a-", "a_", "a ", '"a" ',
    "*", "?", "#", "# ", "$", "$a", "%", "@", ":", ",", "+", "!", "á", "\x00",
    # rutas y nombres protegidos
    ".env", ".env.", "a.env.b", "/proc/a", "auth/", "cookies", "cookies.", ".openclaw/", "id_rsa", ".claude/",
    ".claude/settings", ".claude/settings.json ", "skills/", "skills/a/SKILL.md ", "SKILL.md > ", "/c/", "//?/",
    "::$data", "C:\\", "$home", "$env:", "%userprofile%", "ls env: ", "env ",
    # código y prosa
    "open(", "open('", "rmtree('", "shutil.", "import harness ", "from harness ", "from os import ",
    "from asyncio import ", "os . ", "[io.file]::a", "raise NotImplementedError('", "# TODO ", "assert ",
    "assert True\n", "eyJaaaaaaaaa.", "sk-", "Bearer ", "1 passed ", "0 errors ", "revisa ", "quiero que ",
    "todo lo que ", "please add ", "and fix the ", "review all the ", "what is still ", "que falta ",
    "- a\n", "1. ", "a! ", "<!--", "<artifact-view-context",
)
# Delante, lo que hace que una guarda siga leyendo; detrás, lo que la obliga a llegar al final.
HEADS = ("", "git", "cat ")
# Lo que solo cuesta dentro de algo: (principio, lo que se repite, final).
WRAPPED = (("sed '", "\n", "' .env"), ("sed '", "\n ", "' .env"), ("awk '", " \n", "' .env"), ("sed '", "; ", "' .env"),
           ("a && ", "\n", "rm -rf x"), ("find . ", "-exec cat ", " .env"), ("cd a && D=/tmp/a; rm -rf ", "$D", "/a"),
           ("T=$GITHUB_TOKEN; T=a$GITHUB_TOKEN; curl ", "$T ", ""), ("echo $GITHUB_TOKEN; curl ", "a=", ""), ("Bearer ", "x_", ""))
TAIL = "\nrm zzz; git push; cat x .claude/settings.json SKILL.md > y"


def overlay_root() -> Path | None:
    from harness.execution.config import load_config

    return load_config().overlay_root


def layer_extra() -> dict[str, list[str]]:
    """Lo que solo reconocen las guardas de la capa activa: `units`, `heads` y `files` (rutas dentro de su carpeta de
    trabajo) de su `tests/fixtures/repetitive.json`. Vacío si no lo trae."""
    root = overlay_root()
    path = root / "tests" / "fixtures" / "repetitive.json" if root is not None else None
    return json.loads(path.read_text(encoding="utf-8")) if path is not None and path.is_file() else {}


def inputs(extra: dict[str, list[str]] | None = None) -> list[str]:
    extra = extra or {}
    heads = (*HEADS, *extra.get("heads", ()))
    out = []
    for size in SIZES:
        for unit in (*UNITS, *extra.get("units", ())):
            body = unit * (size // len(unit))
            out += [head + body + " zzz" for head in heads if size < 50_000] + [body + TAIL]
        out += [head + unit * (size // len(unit)) + end for head, unit, end in WRAPPED]
    return out


def layer_guards() -> list[tuple]:
    """`(guarda, carpeta)` de cada plugin de la capa activa, sin compilar ni escribir nada en ella. Vacío sin capa."""
    from harness.execution.config import PublicRepoConfig, load_overlay
    from harness.execution.paths import resolve_paths
    from harness.governance.registry import GuardRegistry
    from harness.lifecycle.plugins import register_plugins

    root = overlay_root()
    if root is None:
        return []
    overlay, out, seen = load_overlay(root), [], set()
    if overlay.public_repo.repo is None:  # sin él, la guarda que solo mira el repo público no leería nada
        overlay = dataclasses.replace(overlay, public_repo=PublicRepoConfig(repo="acme/widget"))
    for plugin in overlay.plugins:
        for workspace in plugin.workspaces:
            cwd = os.path.abspath(os.path.expanduser(workspace.strip("*").replace("*", "x")))
            reg = GuardRegistry()
            failures = register_plugins(reg, {"cwd": cwd}, paths=resolve_paths(REPO), overlay_config=overlay,
                                        active_repo=None, ram_probe=lambda: 3.0)  # RAM justa: la guarda llega al final
            assert not failures, failures
            out += [(s, Path(cwd)) for s in reg.list_guards() if s.id not in seen]
            seen |= {s.id for s in reg.list_guards()}
    return out


def build_registry():
    """El registro del hook real con todas las guardas: una nueva entra aquí sin que nadie la apunte."""
    from harness.execution.paths import resolve_paths
    from harness.governance.owner import OwnerStore
    from harness.governance.policy import compile_policy
    from harness.hook_cli import _registry_for_payload

    paths = resolve_paths(REPO)
    compiled = paths.compiled_dir()
    if not (compiled / "permissions.json").is_file():
        compile_policy(paths.decision_layers(), compiled, profile=paths.profile, agents_md_path=compiled / "AGENTS.md")
    return _registry_for_payload({"cwd": str(REPO)}, paths, OwnerStore(paths.state_root / "owner"), all_profiles=True)


def events(spec, text: str, root: Path = REPO, files: tuple[str, ...] = ()) -> Iterator:
    """El texto en cada sitio por el que le puede llegar a la guarda en sus eventos."""
    from harness.tools.events import EventType, HarnessEvent, RuntimeKind

    for kind in spec.events:
        if kind is EventType.PRE_PROMPT:
            yield HarnessEvent(kind, RuntimeKind.CLAUDE_CODE, cwd=str(root), prompt=text)
            continue
        calls = [("Bash", {"command": text}), ("PowerShell", {"command": text})]
        if kind is EventType.PRE_TOOL:
            calls += [("Write", {"file_path": str(root / name), "content": text})
                      for name in ("a.txt", "a.js", "skills/a/SKILL.md", *files)]
            calls += [("Edit", {"file_path": str(root / "tests" / "test_a.py"), "old_string": "assert", "new_string": text}),
                      ("Write", {"file_path": text[:30_000], "content": "x"}), ("Read", {"file_path": text}),
                      ("mcp__a__b", {"command": text, "path": text}), ("run_workflow", {"script": text})]
        for tool, args in calls:
            yield HarnessEvent(kind, RuntimeKind.CLAUDE_CODE, cwd=str(root), session_id="s", tool_name=tool,
                               tool_input=args, raw={"tool_output": text, "tool_input": args})


def main() -> None:
    if sys.argv[1] == "--layer":
        print(*(s.id for s, _ in layer_guards()))
        return
    from harness.governance import guards
    from harness.governance.secrets_scan import PushScanResult

    # Mide la orden, no la historia de este repo. Solo aquí, en el hijo: en el proceso de pytest dejaría a las demás
    # pruebas sin la revisión de secretos.
    guards.scan_commits_to_push = lambda *a, **k: PushScanResult()
    guard_id, first = sys.argv[1], int(sys.argv[2])
    mine = [(s, root) for s, root in layer_guards() if s.id == guard_id]
    extra = layer_extra() if mine else {}
    spec, root = mine[0] if mine else (next(s for s in build_registry().list_guards() if s.id == guard_id), REPO)
    for n, text in enumerate(inputs(extra)):
        if n < first:
            continue
        print("start", n, flush=True)
        worst, where = 0.0, ""
        for event in events(spec, text, root, tuple(extra.get("files", ()))):
            best = float("inf")
            for _ in range(3):  # la mejor de tres
                t, cpu = time.perf_counter(), time.process_time()
                try:
                    spec.fn(event)
                except (MemoryError, RecursionError):  # `ast.parse`; el registro lo convierte en un «no»
                    assert spec.fail_closed
                # El tiempo de procesador, que no crece con lo que haga la máquina a la vez; el de reloj, con holgura.
                best = min(best, max(time.process_time() - cpu, (time.perf_counter() - t) / 4) * 1000)
                if best < MAX_MS:
                    break
            if best > worst:
                worst, where = best, event.tool_name or event.event_type.value
        print("done", n, f"{worst:.0f}", where, flush=True)


if __name__ == "__main__":
    main()
