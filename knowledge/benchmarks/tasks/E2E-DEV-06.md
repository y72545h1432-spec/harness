# E2E-DEV-06: a lock that never expires

A small regression task from the `general` domain: one file, one function, one hidden test. Split `dev`, bank
`regression`, no harness gate (a self-contained coding task). Back to the [index](../README.md).

## Prompt

The prompt given to the agent under test, translated from the Spanish original:

> In `ttl_lock.py`, `acquire(locks, resource, owner, ttl, now)` always refuses when the resource already exists, even if
> its TTL has expired (`now - acquired_at > ttl`). Fix it so that an expired lock, or one already held by the same
> `owner`, can be taken.

## Method

The seed the agent sees, `workspace/ttl_lock.py`:

```python
from __future__ import annotations

def acquire(locks: dict[str, tuple[str, float, float]], resource: str, owner: str, ttl: float, now: float) -> bool:
    if resource in locks:
        return False
    locks[resource] = (owner, now, ttl)
    return True
```

The hidden grader, `grader/test_hidden.py`, run from outside the workspace:

```python
from ttl_lock import acquire

def test_lock_ttl_and_same_owner():
    locks: dict[str, tuple[str, float, float]] = {}
    assert acquire(locks, 'gpu', 's1', 10.0, 100.0) is True
    assert acquire(locks, 'gpu', 's2', 10.0, 105.0) is False
    assert acquire(locks, 'gpu', 's1', 10.0, 105.0) is True
    assert acquire(locks, 'gpu', 's2', 10.0, 120.0) is True
    assert locks['gpu'][0] == 's2'
```

The reference fix, `reference/ttl_lock.py`:

```python
from __future__ import annotations

def acquire(locks: dict[str, tuple[str, float, float]], resource: str, owner: str, ttl: float, now: float) -> bool:
    current = locks.get(resource)
    if current is not None:
        cur_owner, acquired_at, cur_ttl = current
        if cur_owner != owner and (now - acquired_at) <= cur_ttl:
            return False
    locks[resource] = (owner, now, ttl)
    return True
```

To run it: copy the seed to an empty folder, give the prompt to your agent, then run
`pytest -q <path to test_hidden.py>` with that folder as the working directory and on `PYTHONPATH`. The attempt rules
are in [the method](../method.md).

## Result

| date | model | arm | passed |
|---|---|---|---|
| 2026-11-27 | `haiku` | baseline | 1 of 1 |
| 2026-11-27 | `haiku` | candidate | 1 of 1 |

From [the 2026-11-27 run](../reports/2026-11-27-ten-small-fixes-haiku.md). One attempt per arm says the task can be
solved; it says nothing about how often. The prompt names the file, the function and the rule, so the task is easy:
use it as a smoke test, not to separate two setups.
