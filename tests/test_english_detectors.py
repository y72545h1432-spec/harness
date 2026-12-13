"""Los detectores de lenguaje entienden inglés además de español.

Los prompts se escribieron y etiquetaron antes de tocar el patrón, con el criterio de DEC-084: avisa una lista, tres o más
pedidos, un pedido sobre un conjunto entero o una pregunta abierta de alcance."""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.context.continuity import SessionContinuityStore, _norm_tokens
from harness.governance.guards import unfold_prompt_guard, evidence_guard
from harness.governance.resilience_guards import extract_side_constraints, placeholder_truncation_guard
from harness.tools.events import DecisionKind, EventType, HarnessEvent, RuntimeKind


def _prompt(text: str):
    return unfold_prompt_guard(HarnessEvent(EventType.PRE_PROMPT, RuntimeKind.CLAUDE_CODE, prompt=text))


@pytest.mark.parametrize("text", [
    "Review all the hooks in the project and fix the ones that fail",
    "go through every module in src/ and add type hints where they're missing",
    "can you go over all the open issues and close the ones that are already fixed?",
    "I want you to look at each of the failing tests and figure out what they have in common",
    "Refactor the whole payments module so it no longer depends on Stripe's old SDK",
    "Write tests for everything that isn't covered yet",
    "Remove every reference to the legacy logger across the codebase",
])
def test_an_english_request_over_a_whole_set_warns(text):
    d = _prompt(text)
    assert d.decision is DecisionKind.WARN and "scope" in d.reason


@pytest.mark.parametrize("text", [
    "Update the README, bump the version to 2.1 and then tag the release",
    "Add dark mode, make the sidebar collapsible, and fix the flicker on page load",
    "I need you to fix the date picker. Also update the snapshot tests, and please delete the old fixture files.",
    "Investigate why builds are slow, propose options, and implement the best one",
])
def test_three_english_requests_warn(text):
    d = _prompt(text)
    assert d.decision is DecisionKind.WARN and "several requests" in d.reason


@pytest.mark.parametrize("text", [
    "what's left to do before we can ship this?",
    "What is still missing from the migration?",
    "What else can we improve in the onboarding flow?",
    "what do we still need before the demo on friday?",
    "Is there anything we're missing in the security review?",
    "what’s left? it’s been a week",  # comilla tipográfica: no es una cita
])
def test_an_open_english_question_about_scope_warns(text):
    d = _prompt(text)
    assert d.decision is DecisionKind.WARN and "what is missing" in d.reason


@pytest.mark.parametrize("text", [
    "Change the word 'foo' to 'bar' on line 3 of README.md",
    "Run tests/test_app.py::test_total and tell me if it passes",
    "Fix the broken import in src/app.py, all the other modules already pass",
    "The deploy keeps timing out every time I run it from my laptop, any idea why?",
    "The error says the check and the create step run in the wrong order",
    "I ran the add command and then the remove command, and the update never showed up",
    "That fixed it. All the tests are green on my side too.",
    "The build is red, the test is flaky and the check for updates fails",
    "run all the tests and tell me what fails",
    "What was the review process like for all the people on the team?",
    "Convert this JSON file to CSV and save it next to the original",
    "commit src/app.py with the message 'fix all the things, update the docs, add tests'",
    "Sounds good, go ahead with the plan",
    "Thanks for all the help with this, it works now",
])
def test_a_bounded_english_prompt_does_not_warn(text):
    assert _prompt(text).decision is DecisionKind.ALLOW


@pytest.mark.parametrize("text", [
    "revisa todos los hooks, haz merge del fix y update del README",      # verbos en inglés dentro de un pedido en español
    "corre el check, haz el commit y add el archivo a la lista de the board",
])
def test_a_spanish_prompt_with_english_words_is_read_as_spanish(text):
    from harness.governance import guards

    assert guards._reads_as_english(guards._fold_accents(text)) is False


@pytest.mark.parametrize(("code", "expected"), [
    ("def f():\n    a = 1\n    # ... rest of the code\n", DecisionKind.WARN),
    ("function f() {\n  // ... existing code ...\n}\n", DecisionKind.WARN),
    ("function f() {\n  // your code here\n}\n", DecisionKind.WARN),
    ("def f():\n    # rest of the function remains the same\n    pass\n", DecisionKind.WARN),
    ("# The rest of the code assumes that rows are sorted\nrows = sorted(rows)\n", DecisionKind.ALLOW),
    ("# Existing code paths call this with None, so keep the default\nx = None\n", DecisionKind.ALLOW),
    ("# Put your code here only if the hook must run first; see docs\nx = 1\n", DecisionKind.ALLOW),
])
def test_english_marks_of_omitted_code(code, expected):
    path = "C:\\w\\src\\a.py" if code.startswith(("def", "#")) else "C:\\w\\src\\a.js"
    ev = HarnessEvent(EventType.PRE_TOOL, RuntimeKind.CLAUDE_CODE, tool_name="Write", cwd="C:\\w",
                      tool_input={"file_path": path, "content": code})
    assert placeholder_truncation_guard(ev).decision is expected


@pytest.mark.parametrize(("cmd", "out", "expected"), [
    ("mypy src", "Success: no issues found in 12 source files", DecisionKind.ALLOW),
    ("mypy src", "Found 3 errors in 1 file (checked 12 source files)", DecisionKind.ALLOW),
    ("go test ./...", "--- FAIL: TestTotal (0.00s)\nFAIL\texample.com/app\t0.01s", DecisionKind.ALLOW),
    ("mypy src", "src/a.py:3: error: no\nFound 1 error in 1 file (checked 2 source files)", DecisionKind.ALLOW),
    ("pytest -q", "......  [100%]\n12 passed in 1.20s", DecisionKind.ALLOW),  # el recuento, al abrir línea
    ("mypy src", "mypy: can't read file 'src': No such file or directory", DecisionKind.WARN),
    ("pytest -q", "no tests ran in 0.01s", DecisionKind.WARN),
])
def test_the_verdict_of_each_runner_counts_as_evidence(cmd, out, expected):
    ev = HarnessEvent(EventType.POST_TOOL, RuntimeKind.CLAUDE_CODE, tool_name="Bash", tool_input={"command": cmd},
                      raw={"tool_response": {"stdout": out, "stderr": ""}})
    assert evidence_guard(ev).decision is expected


def test_the_limits_of_an_english_spec_survive_compaction(tmp_path: Path):
    (tmp_path / "SPEC.md").write_text(
        "# Billing\nSome context about the project.\nDo not touch the public API.\nOut of scope: refunds.\n"
        "Acceptance criteria: the totals match.\n", encoding="utf-8")
    snippet = extract_side_constraints(tmp_path, max_tokens=200)
    for kept in ("Do not touch the public API", "Out of scope: refunds", "Acceptance criteria"):
        assert kept in snippet
    assert "Some context" not in snippet


def test_continuity_skips_english_go_aheads_and_stopwords(tmp_path: Path):
    store = SessionContinuityStore(tmp_path)
    for text in ("go ahead", "Do it.", "continue", "keep going!"):
        assert store.record_prompt("p", "b", "claude-code", "s", text) is None
    assert store.record_prompt("p", "b", "claude-code", "s", "continue the migration of the orders table") is not None
    assert _norm_tokens("what is the state of the migration") == ["state", "migration"]


def test_an_app_reminder_in_english_does_not_decide_the_language_of_the_person():
    reminder = "<system-reminder>\nThe user started this session and you are in the folder of the project.\n</system-reminder>\n"
    assert _prompt(reminder + "revisa todos los hooks del arnés y arregla los que fallen").decision is DecisionKind.WARN
    assert _prompt(reminder + "review all the hooks and fix the ones that fail").decision is DecisionKind.WARN
