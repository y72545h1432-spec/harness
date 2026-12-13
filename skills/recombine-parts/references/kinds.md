# The four kinds of piece, broken down

Every piece is of one kind. The kind says what parts it is made of and which questions take it apart. A big piece
usually holds pieces of the other kinds: a system shape has mechanisms inside, and a mechanism carries an idea. When
taking it apart, each part that works on its own goes into the catalog with its own kind and `part_of` pointing to the
whole.

## System shape (`system`)

How a whole is organized: which elements it has and how they pass work to each other. Examples: a chain of steps, a hub
with spokes, a market, a tournament, a loop that corrects itself, layers, a core with plug-ins, a queue with workers, a
chain of command.

| Part | Question that brings it out |
|---|---|
| Elements | Which pieces does it have and what does each one do? |
| Connections | Who passes what to whom, and in what order? |
| Flow | Where does the work come in, where does it go out and where does it pile up? |
| Who decides | Where are decisions made: at the center, in each element or by vote? |
| State | Where is what the system remembers kept, and who can change it? |
| Correction loop | How does it find out that something went wrong, and what does it do? |
| Edges | What stays out, what comes in and what is rejected at the border? |
| Scale | What happens with ten times more work, and which element chokes first? |

To take it apart: remove one element at a time and see whether the whole still works. The one that cannot be removed is
the core; the rest are pieces that can travel alone.

## Mechanism (`mechanism`)

How a specific effect is achieved. Examples: keeping a result under the fingerprint of its recipe, retrying with a
growing wait, quarantining what is doubtful, separating what can be prepared beforehand from what needs the machine
stopped, comparing against an old copy to see what changed.

| Part | Question that brings it out |
|---|---|
| Trigger | What sets it off? |
| Input | What does it receive and from whom? |
| Action | What does it do, step by step, in essence? |
| Memory | What does it keep between one time and the next? |
| Guarantee | What does it promise will always be true afterwards? |
| Cost | What does it spend: time, space, attention, money? |
| How it fails | What happens if the input is odd, if it is cut halfway or if its assumption does not hold? |
| Assumptions | What does it take for granted about its surroundings: scale, order, that nothing changes outside? |

To take it apart: write the guarantee and look for the smallest part that holds it up. That part is almost always an idea
that can travel further than the mechanism.

## Idea (`idea`)

A principle or an observation that holds in many places. Examples: "what did not change is not redone", "everything that
does not need the machine stopped is prepared away from the machine", "show first what is being looked at", "whoever
knows the case best decides".

| Part | Question that brings it out |
|---|---|
| The observation | Which fact of the world makes it true? |
| The assumption it breaks | What was taken as fixed before it? |
| When it holds | What has to be true for it to work? |
| When it does not | Where has it been seen to fail or backfire? |
| Where it comes from | In which field was it born and who uses it today? |
| How it shows | What do you measure to know it is being applied well? |

To take it apart: look for its opposite and ask when the opposite wins. That border is the part that says where it can be
used.

## Structure (`structure`)

How what is stored or organized is arranged, so that something becomes easy. Examples: a tree, an index from each word to
where it appears, a dependency graph, an append-only log, a table keyed by fingerprint, an undo stack, a calendar by time
slots.

| Part | Question that brings it out |
|---|---|
| What it holds | What is the unit and what data does each one carry? |
| How it is ordered | By what rule are units placed next to each other? |
| What it makes easy | Which question does it answer fast? |
| What it makes hard | Which question becomes slow or impossible? |
| How it grows | What happens when a unit is added, changed or removed? |
| What is always true | Which rule is never broken, and who watches it? |
| How it is repaired | What happens if it gets half corrupted? |

To take it apart: write the three questions most often asked of it in the destination and see whether they are the ones
it makes easy. If not, the useful part may be only its order or its rule.

## How to write the shape of a piece

Without the words of its field, and stating the problem, not the solution. Wrong: "the factory changes the mould while
the machine keeps running". Right: "a wait in series where part of the work could be done earlier, while something else
runs". The script only rejects a shape that repeats whole words of the `domain` field; a synonym ("manufacturing" and
"mould") gets through, so you check that yourself.
