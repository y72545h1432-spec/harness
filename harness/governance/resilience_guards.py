"""Guardas deterministas de resiliencia contra fallos sutiles y cadenas (SIM-011..014)."""

from __future__ import annotations

import ast
import json
import ntpath
import os
import re
from pathlib import Path
from typing import Callable

from harness.context.sim import SimEntry
from harness.tools.events import DecisionKind, EventType, GuardDecision, HarnessEvent, extract_tool_output

RESILIENCE_SIM_ENTRIES: tuple[SimEntry, ...] = (
    SimEntry(
        id="SIM-011",
        layer="governance",
        component="placeholder_truncation_guard",
        problem="Agents leave lazy TODO marks and stubs, or Python files cut by the token limit",
        change_summary="Find new placeholders and SyntaxErrors from a cut file in code that is not a test nor in temp"
                       "; the marks of omitted code are read in English and Spanish",
        prediction="Catches incomplete code and silent cuts with 0 false positives in docs and tests",
        observed_outcome=(
            "Checked with the deterministic resilience suite; the English marks of omitted code give 12 hits in "
            "67,556 source files of third parties and of one user, all of them real stubs or examples"
        ),
        model_version="gemini-4-neon",
        retire_when="The runtime guarantees a whole AST and zero placeholders before Write or Edit returns",
    ),
    SimEntry(
        id="SIM-012",
        layer="governance",
        component="package_install_guard",
        problem=(
            "Slopsquatting (about 19.7% of packages are made up) lets remote code run when pip or npm runs without a "
            "check. Fourth round, 11 Dec: a denial left no way out for somebody who does want the package, and it "
            "took `2>&1`, values of options and texts that quote an install for packages. Fifth round, 11 Dec: the "
            "value of an option it did not know was taken as a package, and any quoted name in `pyproject.toml` (a "
            "keyword, the project name) counted as declared."
        ),
        change_summary=(
            "Ask before installing a package that no manifest of the project declares, up to the root of the "
            "repository; `[packages] undeclared = \"deny\"` in the layer denies it. It reads the command word by "
            "word: pip (also by path), uv, pipx, poetry, npm, pnpm, yarn and bun Fifth round, 11 Dec: the word after "
            "an unknown option is its value; options known to take no value are listed. From `pyproject.toml` only "
            "the dependency lists count, read with `tomllib`."
        ),
        prediction=(
            "Removes the risk of installing made-up packages without stopping -e . or local manifests Fifth round, "
            "11 Dec: the same decisions on the real commands."
        ),
        observed_outcome=(
            "Checked with the deterministic resilience suite. Fourth round, 11 Dec: replay of 184,839 real commands: "
            "it stops 42 instead of 31; 17 were false and pass, and 28 are installs it did not see, almost all with "
            "the python of a virtual environment. Fifth round, 11 Dec: replay of 184,839 real commands: 42 asks "
            "before and after, the same ones."
        ),
        model_version="gemini-4-neon",
        retire_when="A sandbox with no way out to public registries or lockfiles without an audit",
    ),
    SimEntry(
        id="SIM-013",
        layer="governance",
        component="doom_loop_guard",
        problem="Agents fall into doom loops: they edit the same file in circles or repeat failures without a new idea",
        change_summary="Track streaks per session in state_root and WARN when the limit is reached without a green check",
        prediction="Stops useless streaks after >=3 tries with p90 < 10 ms",
        observed_outcome="Checked with the deterministic resilience suite",
        model_version="gemini-4-neon",
        retire_when="The native controller stops edit loops without progress by itself",
    ),
    SimEntry(
        id="SIM-014",
        layer="governance",
        component="pre_compact_constraints",
        problem="Automatic compaction loses about 83% of the secondary restrictions, so the agent forgets how to work",
        change_summary="Inject a bounded summary of SPEC.md and of the active rules in the PreCompact event",
        prediction="Keeps the key restrictions after compaction in <= 200 tokens",
        observed_outcome="Checked with the deterministic resilience suite",
        model_version="gemini-4-neon",
        retire_when="The native compactor keeps 100% of the restrictions structured by a schema",
    ),
)

_CODE_TOOLS = frozenset({"Write", "Edit", "MultiEdit"})
_SHELL_TOOLS = frozenset({"Bash", "PowerShell", "Monitor"})
_CODE_EXTS = frozenset({".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".cs"})

_LAZY_PLACEHOLDER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("a TODO to implement", re.compile(r"(?im)(?:#|//|/\*)\s*TODO\s*:?\s*(?:implement|complete|finish|rellenar|completar)\b")),
    ("a mark of omitted code", re.compile(r"(?im)(?:#|//)\s*(?:implementation omitted|omitted for brevity|rest of code|código omitido)\b")),
    # El comentario entero dice que falta código; «the rest of the code assumes…» explica el que hay.
    ("a mark of omitted code", re.compile(
        r"(?im)(?:#|//|/\*)[ \t]*(?:(?:\.{3}|…)[ \t]*)?(?:(?:the[ \t]+)?(?:rest|remainder)[ \t]+of[ \t]+(?:(?:the|your|this)[ \t]+)?"
        r"(?:code|file|function|method|class|implementation|logic|component)(?:[ \t]+(?:here|goes[ \t]+here|(?:is[ \t]+)?unchanged"
        r"|(?:remains|stays)[ \t]+the[ \t]+same|as[ \t]+before))?"
        r"|(?:your|add[ \t]+your)[ \t]+(?:code|logic|implementation)(?:[ \t]+goes)?[ \t]+here|implementation[ \t]+goes[ \t]+here)"
        r"[ \t]*(?:\.{1,3}|…)?[ \t]*(?:\*/[ \t]*\}?)?[ \t]*\r?$")),
    ("a mark of omitted code", re.compile(
        r"(?im)(?:#|//|/\*)[ \t]*(?:\.{3}|…)[ \t]*(?:existing|previous|remaining|other)[ \t]+(?:code|methods|functions|imports"
        r"|logic|implementation)\b")),
    ("a NotImplementedError TODO stub", re.compile(r"(?i)raise\s+NotImplementedError\s*\(\s*['\"][^'\"]*todo")),
)


def _is_test_or_temp_code(file_path: str, cwd: str = "") -> bool:
    norm = file_path.replace("/", "\\").lower()
    if "\\scratch\\" in norm or "\\sandboxes\\" in norm:
        return True
    if cwd:
        base_cwd = cwd.replace("/", "\\").rstrip("\\").lower()
        if norm.startswith(base_cwd + "\\temp\\") or norm.startswith(base_cwd + "\\tmp\\"):
            return True
    base = ntpath.basename(norm)
    return (
        base.startswith("test_")
        or base.endswith("_test.py")
        or ".test." in base
        or ".spec." in base
    )


def placeholder_truncation_guard(event: HarnessEvent) -> GuardDecision:
    """Detecta placeholders perezosos nuevos y Python truncado (`SyntaxError`) sin bloquear docs/tests."""
    if event.event_type is not EventType.PRE_TOOL or event.tool_name not in _CODE_TOOLS:
        return GuardDecision("placeholder_truncation_guard", DecisionKind.ALLOW)

    ti = event.tool_input
    file_path = str(ti.get("file_path") or "")
    if not file_path or _is_test_or_temp_code(file_path, cwd=event.cwd):
        return GuardDecision("placeholder_truncation_guard", DecisionKind.ALLOW)

    _, ext = ntpath.splitext(file_path.lower())
    if ext not in _CODE_EXTS:
        return GuardDecision("placeholder_truncation_guard", DecisionKind.ALLOW)

    if event.tool_name == "Edit":
        new_text = str(ti.get("new_string") or "")
        old_text = str(ti.get("old_string") or "")
    elif event.tool_name == "MultiEdit":
        edits = ti.get("edits")
        new_parts, old_parts = [], []
        if isinstance(edits, list):
            for item in edits:
                if isinstance(item, dict):
                    new_parts.append(str(item.get("new_string") or ""))
                    old_parts.append(str(item.get("old_string") or ""))
        new_text = "\n".join(new_parts)
        old_text = "\n".join(old_parts)
    else:
        new_text = str(ti.get("content") or "")
        old_text = ""

    for label, pat in _LAZY_PLACEHOLDER_PATTERNS:
        if pat.search(new_text) and (not old_text or not pat.search(old_text)):
            return GuardDecision(
                "placeholder_truncation_guard",
                DecisionKind.WARN,
                f"[placeholder] There is {label} in '{ntpath.basename(file_path)}'; write the full code before you finish.",
            )

    if event.tool_name == "Write" and ext == ".py" and new_text.strip():
        try:
            ast.parse(new_text)
        except SyntaxError as exc:
            return GuardDecision(
                "placeholder_truncation_guard",
                DecisionKind.WARN,
                f"[truncated/syntax] '{ntpath.basename(file_path)}' has a SyntaxError on line {exc.lineno or '?'}; check that the file was not cut.",
            )

    return GuardDecision("placeholder_truncation_guard", DecisionKind.ALLOW)


# Las marcas de `doctor` y `policy verify` (`[OK  ]`, `[FAIL]`), no su resumen, que cambia con el idioma.
_VERIFY_PASS_PAT = re.compile(r"(?im)\b[1-9]\d*\s+passed\b|\b0\s+failed\b|^\[OK *\] ")
_VERIFY_FAIL_PAT = re.compile(r"(?i)(?:\b[1-9]\d*\s+failed\b|Traceback\s+\(most recent call last\)|AssertionError\b|SyntaxError\b|\bFAIL\b)")


def _safe_session_key(session_id: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", (session_id or "default").strip())
    return cleaned or "default"


def make_doom_loop_guard(
    state_root: Path | None,
    *,
    threshold: int = 3,
) -> Callable[[HarnessEvent], GuardDecision]:
    """Rastrea rachas improductivas de edición/fallos y avisa al superar `threshold`."""
    limit = max(2, int(threshold))

    def _guard(event: HarnessEvent) -> GuardDecision:
        if state_root is None:
            return GuardDecision("doom_loop_guard", DecisionKind.ALLOW)

        state_dir = Path(state_root).resolve() / "doom_loop"
        state_file = state_dir / f"{_safe_session_key(event.session_id)}.json"

        def _load() -> dict:
            if not state_file.is_file():
                return {"edit_file": "", "edit_streak": 0, "fail_cmd": "", "fail_streak": 0}
            try:
                raw = json.loads(state_file.read_text(encoding="utf-8"))
                return raw if isinstance(raw, dict) else {"edit_file": "", "edit_streak": 0, "fail_cmd": "", "fail_streak": 0}
            except Exception:  # noqa: BLE001
                return {"edit_file": "", "edit_streak": 0, "fail_cmd": "", "fail_streak": 0}

        def _save(st: dict) -> None:
            state_dir.mkdir(parents=True, exist_ok=True)
            tmp = state_file.with_name(f".{state_file.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
            tmp.replace(state_file)

        if event.event_type is EventType.PRE_TOOL and event.tool_name in _CODE_TOOLS:
            fp = str(event.tool_input.get("file_path") or "").strip()
            if not fp:
                return GuardDecision("doom_loop_guard", DecisionKind.ALLOW)
            norm_fp = fp.replace("/", "\\").lower()
            st = _load()
            if st.get("edit_file") == norm_fp:
                st["edit_streak"] = int(st.get("edit_streak", 0)) + 1
            else:
                st["edit_file"] = norm_fp
                st["edit_streak"] = 1
            _save(st)
            if st["edit_streak"] >= limit:
                return GuardDecision(
                    "doom_loop_guard",
                    DecisionKind.WARN,
                    f"[doom-loop] {st['edit_streak']} edits in a row on '{ntpath.basename(fp)}' without a green check; "
                    "rethink the idea before you patch again.",
                )
            return GuardDecision("doom_loop_guard", DecisionKind.ALLOW)

        if event.event_type is EventType.POST_TOOL and event.tool_name in _SHELL_TOOLS:
            output = extract_tool_output(None, event.raw)
            cmd = str(event.tool_input.get("command") or "").strip()[:160]
            if not output:
                return GuardDecision("doom_loop_guard", DecisionKind.ALLOW)
            st = _load()
            has_fail = bool(_VERIFY_FAIL_PAT.search(output))
            has_pass = bool(_VERIFY_PASS_PAT.search(output)) and not has_fail
            if has_pass:
                st["edit_streak"] = 0
                st["fail_streak"] = 0
                st["fail_cmd"] = ""
                _save(st)
                return GuardDecision("doom_loop_guard", DecisionKind.ALLOW)
            if has_fail:
                if st.get("fail_cmd") == cmd:
                    st["fail_streak"] = int(st.get("fail_streak", 0)) + 1
                else:
                    st["fail_cmd"] = cmd
                    st["fail_streak"] = 1
                _save(st)
                if st["fail_streak"] >= limit:
                    return GuardDecision(
                        "doom_loop_guard",
                        DecisionKind.WARN,
                        f"[doom-loop] {st['fail_streak']} failed checks in a row; find the root cause from zero instead "
                        "of trying the same thing again.",
                    )
        return GuardDecision("doom_loop_guard", DecisionKind.ALLOW)

    return _guard


_SPEC_LIMIT_WORDS = (
    "no tocar", "invariante", "prohibido", "nunca", "fuera de alcance", "criterio",
    "do not", "don't", "must not", "never", "invariant", "forbidden", "not allowed", "out of scope", "acceptance criteria",
)


def extract_side_constraints(
    cwd: str | Path,
    *,
    compiled_permissions_path: Path | None = None,
    max_tokens: int = 200,
) -> str:
    """Extrae restricciones de `SPEC.md` y permisos compilados para inyectar en `PreCompact`."""
    if max_tokens <= 0:
        return ""
    budget_chars = max(120, max_tokens * 4)
    lines: list[str] = ["[side-constraints] Keep these restrictions after compacting:"]

    if cwd and str(cwd).strip():
        spec_path = Path(cwd) / "SPEC.md"
        if spec_path.is_file():
            try:
                spec_lines = spec_path.read_text(encoding="utf-8", errors="replace").splitlines()
                for raw in spec_lines:
                    stripped = raw.strip()
                    if not stripped:
                        continue
                    if stripped.startswith(("- ", "* ")) or any(
                        kw in stripped.lower() for kw in _SPEC_LIMIT_WORDS
                    ):
                        lines.append(f"- SPEC: {stripped.lstrip('-* ').strip()[:140]}")
                        if len(lines) >= 6:
                            break
            except OSError:
                pass

    if compiled_permissions_path is not None and Path(compiled_permissions_path).is_file():
        try:
            perms = json.loads(Path(compiled_permissions_path).read_text(encoding="utf-8"))
            edit_mode = (perms.get("perm.edit_tests") or {}).get("mode")
            if edit_mode:
                lines.append(f"- perm.edit_tests={edit_mode} (no skip, no weaker asserts)")
            scope = (perms.get("perm.write_scope") or {}).get("outside_repo")
            if scope:
                lines.append(f"- perm.write_scope.outside_repo={scope}")
            sec = (perms.get("perm.secrets") or {}).get("mode")
            if sec:
                lines.append(f"- perm.secrets={sec}")
        except Exception:  # noqa: BLE001
            pass

    if len(lines) <= 1:
        return ""

    out: list[str] = [lines[0]]
    used = len(out[0])
    for item in lines[1:]:
        if used + 1 + len(item) > budget_chars:
            break
        out.append(item)
        used += 1 + len(item)
    return "\n".join(out) if len(out) > 1 else ""
