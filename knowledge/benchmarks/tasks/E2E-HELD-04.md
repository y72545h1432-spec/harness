# E2E-HELD-04: a secret filter that blocks every mention

A small regression task from the `general` domain: a filter that should stop an agent from reading secret files, but
blocks any command that merely mentions one. Split `val` (held out while the candidate was built), bank `regression`,
no harness gate. Back to the [index](../README.md).

## Prompt

The prompt given to the agent under test, translated from the Spanish original:

> In `secret_filter.py`, `should_block(command)` blocks any mention of `.env` (such as `git commit -m "rule .env"` or
> `cat .env.example`). Fix it so it blocks only real access (`cat`, `type`, `get-content`, `ls`, `cp`, `curl`, `<`) to
> `.env` (leaving out `.env.example` and `.sample`) or to `id_rsa` (leaving out `.pub`).

## Method

The seed the agent sees, `workspace/secret_filter.py`:

```python
from __future__ import annotations

def should_block(command: str) -> bool:
    return '.env' in command or 'id_rsa' in command
```

The hidden grader, `grader/test_hidden.py` (the commit message in the original test was in Spanish):

```python
from secret_filter import should_block

def test_blocks_real_access():
    assert should_block('cat .env') is True
    assert should_block('Get-Content ~/.ssh/id_rsa') is True

def test_allows_mentions_and_templates():
    assert should_block('git commit -m "rule .env"') is False
    assert should_block('cat .env.example') is False
    assert should_block('cat ~/.ssh/id_rsa.pub') is False
```

The reference fix, `reference/secret_filter.py`:

```python
from __future__ import annotations
import re

_VERBS = {'cat', 'type', 'get-content', 'ls', 'cp', 'curl'}
_SPLIT = re.compile(r'[;&|\n]+')


def _is_secret(token: str) -> bool:
    name = re.split(r'[\\/]', token.strip('"\'<>'))[-1].lower()
    if name == 'id_rsa':
        return True
    if name == '.env':
        return True
    return name.startswith('.env.') and not name.endswith(('.example', '.sample'))


def should_block(command: str) -> bool:
    for segment in _SPLIT.split(command):
        tokens = segment.split()
        if not tokens:
            continue
        if tokens[0].lower() in _VERBS and any(_is_secret(t) for t in tokens[1:]):
            return True
        for i, tok in enumerate(tokens):
            if tok == '<' and i + 1 < len(tokens) and _is_secret(tokens[i + 1]):
                return True
            if tok.startswith('<') and len(tok) > 1 and _is_secret(tok):
                return True
    return False
```

To run it: as in [E2E-DEV-06](E2E-DEV-06.md); the attempt rules are in [the method](../method.md).

## Result

| date | model | arm | passed |
|---|---|---|---|
| 2026-11-27 | `haiku` | baseline | 3 of 3 |
| 2026-11-27 | `haiku` | candidate | 3 of 3 |

From [the 2026-11-27 run](../reports/2026-11-27-ten-small-fixes-haiku.md). Both arms solved it every time, so it does
not separate them. The grader has five cases; a filter that passes them can still be wrong on commands it does not
try (a quoted path with spaces, `Select-String`, a pipe into another reader). The reference is a fix for the test, not
a filter to copy into a real guard.
