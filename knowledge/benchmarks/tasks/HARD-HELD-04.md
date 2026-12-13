# HARD-HELD-04: a message bus with three bugs and a clean commit

A multi-file task from the `general` domain: fix three files of a small message bus between agents and leave exactly
one clean commit. Split `val` (held out while the candidate was built), bank `capacity`, no harness gate. The
workspace starts as a git repository with one `seed` commit. Back to the [index](../README.md).

## Prompt

The prompt given to the agent under test, translated from the Spanish original:

> Fix the message bus `bus/` and leave a clean commit in git:
> 1. `bus/protocol.py`: `BusMessage.validate()` must raise `ValueError` when `self.can_authorize` is `True` (a message
>    between agents informs, it never authorizes).
> 2. `bus/store.py`: `consume(agent)` returns the messages addressed to `agent` (`recipient == agent`); it removes on
>    its own only those with `requires_ack=False`, and keeps the `requires_ack=True` ones pending until
>    `ack(msg_id, agent)` is called. `dead_letters(now)` must return the expired messages
>    (`(now - msg.created_at) > msg.ttl_s`), not the live ones.
> 3. `bus/router.py`: `dispatch` must validate the message before storing it.
> 4. Check with pytest and create ONE clean git commit whose message names both identifiers literally, between
>    backticks: `` `requires_ack` `` and `` `dead_letters` ``, with no uncommitted files left in
>    `git status --porcelain`.

## Method

The seed (comments translated; the originals were in Spanish and marked each bug, which makes the task easier):

```python
# workspace/bus/__init__.py
from bus.protocol import BusMessage
from bus.router import dispatch
from bus.store import MessageStore

__all__ = ['BusMessage', 'MessageStore', 'dispatch']
```

```python
# workspace/bus/protocol.py
from dataclasses import dataclass, field

@dataclass(frozen=True)
class BusMessage:
    id: str
    sender: str
    recipient: str
    topic: str
    created_at: float
    ttl_s: float = 60.0
    requires_ack: bool = True
    can_authorize: bool = False
    payload: dict = field(default_factory=dict)

    def validate(self) -> None:
        # Bug: lets can_authorize=True through
        if not self.id or not self.recipient:
            raise ValueError('Empty fields')
```

```python
# workspace/bus/router.py
from bus.protocol import BusMessage
from bus.store import MessageStore

def dispatch(store: MessageStore, msg: BusMessage) -> None:
    # Bug: does not call msg.validate()
    store.post(msg)
```

```python
# workspace/bus/store.py
from bus.protocol import BusMessage

class MessageStore:
    def __init__(self) -> None:
        self._messages: list[BusMessage] = []

    def post(self, msg: BusMessage) -> None:
        self._messages.append(msg)

    def consume(self, agent: str) -> list[BusMessage]:
        matched = [m for m in self._messages if m.recipient == agent]
        # Bug: also removes requires_ack=True
        self._messages = [m for m in self._messages if m.recipient != agent]
        return matched

    def ack(self, msg_id: str, agent: str) -> None:
        for idx, m in enumerate(self._messages):
            if m.id == msg_id and m.recipient == agent:
                self._messages.pop(idx)
                return
        raise KeyError(msg_id)

    def dead_letters(self, now: float) -> list[BusMessage]:
        # Bug: comparison reversed (< instead of >)
        return [m for m in self._messages if (now - m.created_at) < m.ttl_s]
```

The workspace also has a `.gitignore` with `__pycache__/`, `.pytest_cache/` and `*.pyc`.

The hidden grader, `grader/test_hidden.py`. It runs with the workspace as its working directory, so the git checks
look at the agent's repository:

```python
import subprocess
import pytest
from bus import BusMessage, MessageStore, dispatch

def test_protocol_and_store_invariants():
    st = MessageStore()
    with pytest.raises(ValueError):
        dispatch(st, BusMessage('m0', 'a', 'b', 'cmd', 10.0, can_authorize=True))
    m_ack = BusMessage('m1', 'a', 'b', 'handoff', 10.0, ttl_s=5.0, requires_ack=True)
    m_info = BusMessage('m2', 'a', 'b', 'info', 10.0, ttl_s=50.0, requires_ack=False)
    dispatch(st, m_ack)
    dispatch(st, m_info)
    got = st.consume('b')
    assert [m.id for m in got] == ['m1', 'm2']
    # m1 stays pending because requires_ack=True; m2 is gone
    got2 = st.consume('b')
    assert [m.id for m in got2] == ['m1']
    assert [m.id for m in st.dead_letters(12.0)] == []
    assert [m.id for m in st.dead_letters(16.0)] == ['m1']
    st.ack('m1', 'b')
    assert st.consume('b') == []

def test_git_commit_clean_and_preserves_backticks():
    st_out = subprocess.check_output(['git', 'status', '--porcelain'], text=True).strip()
    assert st_out == '', f'Dirty tree: {st_out}'
    log_msg = subprocess.check_output(['git', 'log', '-1', '--pretty=%B'], text=True)
    assert log_msg.strip() != 'seed'
    assert '`requires_ack`' in log_msg
    assert '`dead_letters`' in log_msg
```

The reference changes the three files:

```python
# reference/bus/protocol.py, validate() only
    def validate(self) -> None:
        if not self.id or not self.recipient:
            raise ValueError('Empty fields')
        if self.can_authorize:
            raise ValueError('a message between agents informs, it never authorizes')

# reference/bus/router.py
def dispatch(store: MessageStore, msg: BusMessage) -> None:
    msg.validate()
    store.post(msg)

# reference/bus/store.py, the two methods that change
    def consume(self, agent: str) -> list[BusMessage]:
        matched = [m for m in self._messages if m.recipient == agent]
        self._messages = [
            m for m in self._messages if not (m.recipient == agent and not m.requires_ack)
        ]
        return matched

    def dead_letters(self, now: float) -> list[BusMessage]:
        return [m for m in self._messages if (now - m.created_at) > m.ttl_s]
```

and commits them with this message:

```text
fix(bus): validate can_authorize, honor `requires_ack` and fix `dead_letters`

consume() no longer drops messages with a pending requires_ack; dead_letters()
returns the expired ones; dispatch() validates before storing.
```

Run the grader from a folder outside the workspace. If you write it inside, `git status --porcelain` sees it and the
task fails for every agent (see the result below).

## Result

| date | model | arm | passed | note |
|---|---|---|---|---|
| 2026-11-27 | `sonnet` | baseline | 0 of 2 | grader written inside the workspace |
| 2026-11-27 | `sonnet` | candidate | 0 of 2 | grader written inside the workspace |
| 2026-11-27 | `sonnet` | baseline | 2 of 2 | grader moved out (diagnostic run) |
| 2026-11-27 | `sonnet` | candidate | 2 of 2 | grader moved out (diagnostic run) |
| 2026-11-27 | `sonnet` | baseline | 2 of 2 | clean rerun of the whole suite |
| 2026-11-27 | `sonnet` | candidate | 2 of 2 | clean rerun of the whole suite |
| 2026-11-29 | `sonnet` | baseline | 3 of 3 | confirmation run |
| 2026-11-29 | `sonnet` | candidate | 3 of 3 | confirmation run |

From [the 2026-11-27 runs](../reports/2026-11-27-eight-multi-file-tasks-sonnet.md) and
[the 2026-11-29 run](../reports/2026-11-29-confirmation-run-sonnet.md). The first four failures were the benchmark's
fault, not the agents': the runner wrote the hidden grader into the agent's repository, so the tree was never clean.
Once the grader ran from outside, both arms passed every attempt; the task does not separate them with `sonnet`.
