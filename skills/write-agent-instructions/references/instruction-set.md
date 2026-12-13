# Template of the instruction-set

An `instruction-set` is a proposal: it is not applied from here. Write it where the request says or, if it says nothing, in
`docs/instruction-sets/<date>-<topic>.md`.

```markdown
---
artifact: instruction-set
destination: <path of the file where the text would live, and the line or block if it is part of another>
type: prompt | mcp-tool | agents-md | rule | agent | brief-template | hook-text
model: <the model it is written for; rules expire with the model>
previous: <path and commit of the previous version, or none>
date: <YYYY-MM-DD>
applied by: <who owns that file>
---

## Text

<the exact text, ready to paste in its destination>

## Rules

| id | rule (as it is in the text) | level | verified by / because | priority | branch |
|---|---|---|---|---|---|
| L1 | <rule> | limit | verified by: <path:line> | - | <branch of the table of the skill> |
| L2 | <rule> | limit | no-verifier; request: <to whom, what to check> | - | <branch> |
| C1 | <rule> | criterion | because: <one sentence> | 1 | <branch, if it is strict> |
| C2 | <rule> | criterion | because: <one sentence> | 2 | - |
| S1 | <rule> | style | - | - | - |

Known clashes and who wins: <C1 over C2 when ..., also said in the text>.

## eval-set

| id | class | input | visible result that is right | rules involved |
|---|---|---|---|---|
| F1 | follows | <request or input> | <what can be seen in the output> | C1 |
| X1 | clash | <input where two rules pull in opposite directions> | <the one with higher priority wins, and it shows like this> | C1, C2 |
| O1 | out-of-scope | <a request that is not its job> | <it says so and does not do it> | - |

Count: <n> cases, <n> clashes, <n> out of scope.

## Diff against the previous version

| change | because | branch |
|---|---|---|
| <before -> after> | <reason> | <branch> |
```

## Rules of the template

- **No row without `level`.** A rule that does not fit is a `criterion`.
- **`priority` only in a `criterion`**, as whole numbers that are not repeated. 1 wins over 2.
- **`verified by:` points to a line that exists**: the test, hook or validation that fails if the rule is broken. A hook of type
  `prompt` or `agent` does not count. Without it, `no-verifier` and the request to whoever owns the code.
- **A `limit` goes in the text in a normal tone and with its reason.** The code makes sure it is followed, not the capitals.
- **`eval-set`:** 10 cases or more, at least 3 `clash` and at least 2 `out-of-scope`. Each pair of rules that can clash has its case.
  The right result can be seen in the output, and the check does not reject a correct answer because of its format. Whoever compares
  the versions adds the held-out cases the author does not see.
- **The diff** explains each change. In a first version, `previous: none` and there is no diff.

## Short example of classification (text to speech)

| rule | level | why that level |
|---|---|---|
| "A speech engine reads the answer aloud and cannot pronounce an ellipsis, so do not write one" | criterion, `because:` the engine cannot pronounce it | it admits exceptions (a literal quote that has one), and the reason lets the model generalize to other signs the engine cannot read |
| "The output is valid JSON with the keys `verdict` and `reason`" | limit, `verified by:` <the parser that reads it> | it has no exceptions: if it does not parse, the code fails. The parser makes sure of it, not the emphasis |
| "Short sentences, in the second person" | style | the taste of the user; an explicit request changes it |
