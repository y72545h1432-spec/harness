# Evidence

Measured summary of every guard in the core. Generated from `knowledge/guards/sim.jsonl`, the guard registry,
and `benchmarks/fp_bank/` — do not edit by hand; regenerate with `harness knowledge evidence`.

| Guard | SIM | Profile | Events | Bank (stop / pass) | p90 | FP rate |
| --- | --- | --- | --- | --- | --- | --- |
| [`credentials_guard`](guards/credentials_guard.md) | SIM-001 | always-on | PreTool | 26 / 22 | 0.242 ms | 0.00 % (205) |
| [`heredoc_guard`](guards/heredoc_guard.md) | SIM-002 | general, projects | PreTool | 1 / 4 | 0.005 ms | 0.00 % (205) |
| [`evidence_guard`](guards/evidence_guard.md) | SIM-003 | general, projects | PostTool | 1 / 22 | 0.034 ms | 0.00 % (28) |
| [`prefix_door_guard`](guards/prefix_door_guard.md) | SIM-004 | always-on | PreTool | 23 / 18 | 0.575 ms | 0.00 % (205) |
| [`veto_guard`](guards/veto_guard.md) | SIM-005 | general, projects | PreTool | 1 / 1 | 0.471 ms | 0.00 % (205) |
| [`tests_integrity_guard`](guards/tests_integrity_guard.md) | SIM-006 | general, projects | PreTool | 5 / 7 | 0.011 ms | 0.00 % (205) |
| [`permissions_guard`](guards/permissions_guard.md) | SIM-007 | always-on | PreTool | 2 / 3 | 0.003 ms | 0.00 % (205) |
| [`secrets_scan_guard`](guards/secrets_scan_guard.md) | SIM-010 | always-on | PreTool | 6 / 12 | 0.018 ms | 0.00 % (205) |
| [`placeholder_truncation_guard`](guards/placeholder_truncation_guard.md) | SIM-011 | general, projects | PreTool | 3 / 6 | 0.017 ms | 0.00 % (205) |
| [`package_install_guard`](guards/package_install_guard.md) | SIM-012 | general, projects | PreTool | 5 / 10 | 0.039 ms | 0.00 % (205) |
| [`doom_loop_guard`](guards/doom_loop_guard.md) | SIM-013 | general, projects | PreTool, PostTool | 1 / 1 | 1.787 ms | 0.00 % (233) |
| [`tool_boundary_guard`](guards/tool_boundary_guard.md) | SIM-021 | general, projects | PreTool | 1 / 1 | 0.005 ms | 0.00 % (205) |
| [`skill_coupling_guard`](guards/skill_coupling_guard.md) | SIM-024 | projects | PreTool | 2 / 3 | 0.014 ms | 0.00 % (205) |
| [`memory_index_budget_guard`](guards/memory_index_budget_guard.md) | SIM-025 | general, projects | PreTool | 1 / 1 | 0.005 ms | 0.00 % (205) |
| [`memory_quote_guard`](guards/memory_quote_guard.md) | SIM-026 | general, projects | PreTool | 1 / 1 | 0.005 ms | 0.00 % (205) |
| [`confirm_guard`](guards/confirm_guard.md) | SIM-028 | always-on | PreTool | 29 / 34 | 0.851 ms | 0.00 % (205) |
| [`unfold_prompt_guard`](guards/unfold_prompt_guard.md) | SIM-029 | projects | PrePrompt | 7 / 41 | 0.155 ms | 2.44 % (41) |
| [`harness_self_guard`](guards/harness_self_guard.md) | SIM-033 | always-on | PreTool | 49 / 44 | 0.207 ms | 0.00 % (205) |

## How to reproduce or challenge

```powershell
python -X utf8 -m harness sim measure
python -X utf8 -m harness conformance run
python -X utf8 -m harness knowledge guards --check
python -X utf8 -m harness knowledge evidence --check
```

See [`OPEN_QUESTIONS.md`](OPEN_QUESTIONS.md) for open challenges and [`TEMPLATE.md`](TEMPLATE.md) for how
to submit a replication or refutation.
