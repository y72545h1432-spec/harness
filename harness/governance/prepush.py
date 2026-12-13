"""F2 (refs) en sombra: el pre-push que lee los refs de la stdin de git (bloque 0, parte 3).

Decide por cada ref `<local ref> <local sha> <remote ref> <remote sha>` si "rechazaría" (non-fast-forward, borrado
de rama remota, sha remoto desconocido) y lo anota en `state_root/shadow/prepush_refs.jsonl`. **Nace en sombra
(regla SIM):** el código de salida es siempre 0. Al salir de sombra, un `verdict: error` (git falló) debe fallar
CERRADO (rc != 0) y un `would_reject` rechazar (rc != 0); hoy no se bloquea nada.
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from harness.context.sim import SimEntry

# Variables de entorno que delatan una shell de agente. La fuente final es la ficha de cada runtime (G1), aún no
# construida; hasta entonces es esta constante (CLAUDECODE: Claude Code; ANTIGRAVITY_AGENT: Antigravity).
AGENT_ENV_VARS: tuple[str, ...] = ("CLAUDECODE", "ANTIGRAVITY_AGENT")
OWNER_PUSH_VAR = "HARNESS_OWNER_PUSH"
HOOK_MARKER = "# harness-prepush-hook"

PREPUSH_SIM_ENTRIES: tuple[SimEntry, ...] = (
    SimEntry(
        id="prepush_refs",
        layer="governance",
        component="prepush",
        problem=(
            "the git guard read the text of the command and not its effect: a forced push written in an indirect way "
            "(`G=git; $G push -f`) or the deletion of a remote branch went through unseen"
        ),
        change_summary=(
            "pre-push that reads the refs from stdin: non-fast-forward, remote deletion or unknown remote sha -> it would "
            "reject, unless HARNESS_OWNER_PUSH=1 and no agent variable (CLAUDECODE, ANTIGRAVITY_AGENT). In shadow mode: "
            "rc 0 always, recorded in shadow/prepush_refs.jsonl"
        ),
        prediction=(
            "p90 < 50 ms and < 5 % false positives in at least 20 real pushes; open case: the terminal inside the "
            "Antigravity IDE when a person types (does it carry ANTIGRAVITY_AGENT?)"
        ),
        observed_outcome="pending: no real pushes measured yet",
        model_version="claude-sonnet-5-5",
        retire_when="the git server protects the branches by itself (branch protection or similar) in every remote",
        status="pending",
    ),
)


def _is_null(sha: str) -> bool:
    return bool(sha) and set(sha) == {"0"}


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20
    )


def parse_ref_lines(text: str) -> list[tuple[str, str, str, str]]:
    out: list[tuple[str, str, str, str]] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 4:
            out.append((parts[0], parts[1], parts[2], parts[3]))
    return out


def classify_ref(repo: Path, local_sha: str, remote_sha: str) -> tuple[str, str]:
    """`(verdict_crudo, reason)` con verdict en pass|would_reject|error, antes de aplicar la salida del dueño."""
    if _is_null(local_sha):
        return "would_reject", "borrado_rama_remota"
    if _is_null(remote_sha):
        return "pass", "rama_nueva"
    ex = _git(repo, "cat-file", "-e", f"{remote_sha}^{{commit}}")
    if ex.returncode != 0:
        return "would_reject", "remote_sha_desconocido"
    anc = _git(repo, "merge-base", "--is-ancestor", remote_sha, local_sha)
    if anc.returncode == 0:
        return "pass", "avance_normal"
    if anc.returncode == 1:
        return "would_reject", "no_fast_forward"
    return "error", f"git_rc_{anc.returncode}"


def agent_vars_present(env: Mapping[str, str]) -> list[str]:
    return [v for v in AGENT_ENV_VARS if env.get(v)]


def run_prepush(
    remote_name: str,
    remote_url: str,
    stdin_text: str,
    state_root: Path,
    *,
    repo: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """Procesa las líneas del pre-push, anexa una línea de sombra por ref y devuelve siempre 0."""
    env = os.environ if env is None else env
    repo = Path(repo) if repo else Path.cwd()
    try:
        top = _git(repo, "rev-parse", "--show-toplevel")
        repo_root = top.stdout.strip() if top.returncode == 0 and top.stdout.strip() else str(repo)
    except Exception:  # noqa: BLE001
        repo_root = str(repo)
    agents = agent_vars_present(env)
    owner_mark = env.get(OWNER_PUSH_VAR) == "1"
    out_path = Path(state_root) / "shadow" / "prepush_refs.jsonl"
    for local_ref, local_sha, remote_ref, remote_sha in parse_ref_lines(stdin_text):
        t0 = time.perf_counter()
        try:
            verdict, reason = classify_ref(Path(repo_root), local_sha, remote_sha)
        except Exception as exc:  # noqa: BLE001 - en sombra no se bloquea; al salir de sombra, error = falla cerrado
            verdict, reason = "error", f"{type(exc).__name__}"
        if verdict == "would_reject" and owner_mark and not agents:
            verdict, reason = "pass", f"salida_dueno:{reason}"
        rec: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "repo": repo_root, "remote": remote_name,
            "local_ref": local_ref, "remote_ref": remote_ref,
            "local_sha": local_sha[:8], "remote_sha": remote_sha[:8],
            "verdict": verdict, "reason": reason, "owner_mark": owner_mark, "agent_vars": agents,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with out_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass
    return 0


def hook_script(code_root: Path) -> str:
    cr, py = (shlex.quote(Path(p).as_posix()) for p in (code_root, sys.executable))
    return (
        "#!/bin/sh\n"
        f"{HOOK_MARKER} (shadow mode: it records, it never blocks)\n"
        f'PYTHONPATH={cr} {py} -X utf8 -m harness prepush "$@" || exit 0\n'
        "exit 0\n"
    )


def install_hook(repo: Path, code_root: Path) -> tuple[int, str]:
    """Escribe el hook `pre-push` del repo (respeta worktrees). No pisa uno ajeno: devuelve rc != 0."""
    proc = _git(Path(repo), "rev-parse", "--path-format=absolute", "--git-path", "hooks")
    if proc.returncode != 0:
        return 1, f"not a git repository: {proc.stderr.strip()}"
    hooks = Path(proc.stdout.strip())
    hooks.mkdir(parents=True, exist_ok=True)
    target = hooks / "pre-push"
    if target.exists() and HOOK_MARKER not in target.read_text(encoding="utf-8", errors="replace"):
        return 2, f"{target} already has a pre-push hook of someone else; it is not replaced"
    target.write_text(hook_script(code_root), encoding="utf-8", newline="\n")
    try:
        target.chmod(0o755)
    except OSError:
        pass
    return 0, str(target)


def main_cli(argv: Iterable[str], state_root: Path, code_root: Path) -> int:
    args = list(argv)
    if args and args[0] == "install":
        repo = "."
        if "--repo" in args:
            i = args.index("--repo")
            repo = args[i + 1] if i + 1 < len(args) else "."
        rc, msg = install_hook(Path(repo), code_root)
        print(msg, file=sys.stderr if rc else sys.stdout)
        return rc
    name = args[0] if args else ""
    url = args[1] if len(args) > 1 else ""
    return run_prepush(name, url, sys.stdin.read(), state_root)
