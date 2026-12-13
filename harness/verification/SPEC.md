# Layer 5: verification (V)

Responsibility:
- Measurement of the guards: false positives with their confidence bound (`fp_measure.py`), shared conformance matrices where
  a known gap counts as a gap (`conformance.py`) and the SIM card of each guard, with its p90, its slowest case and its false
  positive rate (`sim_cards.py`).
- The prompts a person really typed, told apart from what the app or another agent sends by the same channel, replayed on past
  transcripts (`sim_owner_turns.py`), and the cost of a guard on real tool calls (`sim_measure.py`).

Out of this layer: benchmarks of a model or of a whole harness. An experiment of your own is a plugin of your layer.

Boundary rule:
- `verification` (rank 5) imports only from `execution`, `tools`, `context`, `lifecycle` and `governance`.
