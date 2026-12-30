# P4 cumulative cost correction

[中文](2026-11-04-p4-cost-accounting.zh.md)

Evidence: engineering checks and a read-only replay of retained development results. No new model calls.
Task selection, gates, budget amounts and product behavior are unchanged.

Claude Code 2.1.316 resumed result events report session-cumulative `total_cost_usd` and `modelUsage`,
while `result.usage` covers the current invocation. Adding every reported total double-counted earlier
turns. Each episode/arm now keeps a separate validated cumulative baseline (initially zero).
`lead_cumulative_usd` retains the current total; `lead_previous_cumulative_usd` retains the previous trusted
total; `lead_usd` is their difference. `usd`, `known_usd`, episode totals, the budget and summaries use that difference.

`lead_result_usage` stores the current result usage; `lead_model_usage` sums counters across all models.
`cost_cumulative_check` is true only when each of `input_tokens`, `output_tokens`,
`cache_read_input_tokens`, `cache_creation_input_tokens`, accumulated across invocations, equals the
corresponding `modelUsage` counters `inputTokens`, `outputTokens`, `cacheReadInputTokens`,
`cacheCreationInputTokens`. Missing/non-integer/negative counters fail this check. `cost_errors` explains failures.
Missing, nonfinite, negative or decreasing costs, failed usage checks and session ID mismatches make lead
cost unknown (`lead_usd=null`, `usd=null`, `cost_complete=false`). Known child spend remains charged.
The last trusted baseline is preserved, and unknown accounting stops the run; a later receipt cannot
silently heal an unobserved gap. Failures with complete valid receipts still incur their measured cost.

`claude --version` and `claude --help` were checked again: **2.1.316**. Help describes `--max-budget-usd`
as a maximum API-call dollar amount in print mode, without specifying whether resume applies it to
one invocation or the entire session. That scope remains **Unknown** in the plan. The existing operational
envelope remains a scheduling policy, not a guaranteed invoice limit.

Read-only correction from any directory (legacy rows require their exact artifact run directory):

```text
python /path/to/repo/scripts/eval/p4_long_session.py --recompute /path/to/p4dev-results.jsonl --artifacts-root /path/to/p4dev-results-artifacts/20261104-231406Z --tag p4dev --split dev
```

The command prints corrected rows and the normal all/env_clean summaries to stdout; it never writes the
source results or calls preflight/models. New rows contain normalized counters and can be replayed without
`--artifacts-root`. Missing streams, gaps and mismatches stay unknown rather than using old inflated totals.

Note (2026-12-01, #769): a `result` whose `subtype` is not `success` (or `is_error` is true) and whose four `usage`
counters and `total_cost_usd` are all 0 is a crash-cleared receipt and is cost unknown, not a known $0
(`lead_result_error` says so). Cost of the rule: an error result that failed before any API call (really $0) is also
unknown, and the rest of that session becomes unknown. Not caught, still a known $0: a zero result without `subtype`/`is_error`,
with `is_error` as the string "true", or `success` with zero counters. A replay from a row alone uses the stored `subtype`
(the row has no `is_error`). Rows already published are unchanged.

Note (2026-12-01, #770): when one invocation prints several `result` events (rule v2), the verdict fields no longer
read only the last one. The row's `subtype` is the first non-`success` subtype of any turn (else the last turn's, as
before); no new row field is added. `lead_cap_hit` (and so `cap_hit`) is true if any turn ended in
`error_max_budget_usd`. `env_failure` scans every error result for the login/quota text; when it stops a unit whose
several results cannot be summed (`rc` not 0, or the stream goes on after the last result) the lead's spend is unknown,
so the row stays `cost_complete` false with `usd` null instead of recording $0. The cost rule (summed counters,
cumulative cost) and the crash check (#769) are unchanged. A replay from a row alone passes the stored (worst) `subtype`
to the crash check where the stream passes the last turn's, which can only be more conservative. Rows written before
this note hold the last turn's `subtype`, so a first-turn error among several results is visible only in the stream.
`recompute_rows` never rewrites a stored `subtype` / `lead_cap_hit`. The 22 published rows (`p4dev` 6, `p4final` 16)
are single-result, all `success`, so none changes.

Note (2026-12-01, #779): a row judged cost unknown at run time because the `result`'s `session_id` was not the lead's
stayed unknown only in the live row. Replayed from the row alone, `recompute_rows` compared the row's own `session_id`
with itself, so `lead_usd` became known and `side_cost_status` became `Pass` (`usd` stayed null because the original
`cost_complete` was false). The verdict is already in the row as `session_match`, so the replay now also requires
`session_match is not False`; no field or rule is added. A row without `session_match` replays as before. A replay with
the stream was already unknown (the stream's id differs from the row's). The 22 published rows (`p4dev` 6, `p4final` 16)
all store `session_match: true`, so none changes.

Note (2026-12-02, #775): an arm summary can show `side_cost_status = Pass` together with `cost_unknown > 0`. This is
accepted, not a bug. `costs()` in `scripts/eval/p5_costs.py` requires `lead_usd` and `ccx_usd` to be known and the ledger
attribution to be consistent; it does not read the row's `cost_complete`. `cost_complete` is set after
`costs()` runs and can be false for reasons `costs()` does not see (for example the `session_match` check in
`Episode.step` in `p4_long_session.py`; a replay from the row alone keeps the original row's value in `recompute_rows`), so Pass and
`cost_unknown` can coexist. `aggregate` then rolls the rows' Pass up in `p5_costs.py`. Pass cannot stand in for
`cost_unknown`. Each verdict path blocks unknown rows row by row on its own: the P4 summary's `complete` needs
`cost_unknown == 0` (`summary` in `p4_long_session.py`, counted by `arm_summary`); the preregistration marks `cost_unknown > 0` Unknown
([G3](https://github.com/SUPERD6/relayline/blob/33ab84a39da04c358e47f97744eff0ec70ae4713/docs/research/prereg/2026-11-07-unified.md?plain=1#L70), [G4](https://github.com/SUPERD6/relayline/blob/33ab84a39da04c358e47f97744eff0ec70ae4713/docs/research/prereg/2026-11-07-unified.md?plain=1#L85)); `unknown_cost_units` in `unified_summary.py` (`baseline_block`) counts
unknown rows and goes to `BS.baseline_verdict`; the P5 gate needs `cost_complete is True` and a known `usd` on every row
and, in addition, `side_cost_status == "Pass"` (`gates` in `p5_costs.py`); the paired analysis needs `valid()`, which needs a
known `usd` (`unified_summary.py`), with unknown rows counted at the reserve in the all-rows analysis. Some
paths also require Pass on top (`gates` in `p5_costs.py`, `claude_usd` in `unified_summary.py`, `unit` in `handover_overhead.py`).
`cost_known_usd` is the known part by name. So read `cost_unknown` next to `side_cost_status`. No code, field or rule
changes. Of the 22 published rows (`p4dev` 6, `p4final` 16), all have `cost_complete: true` (counted from the local,
uncommitted `.ccx/eval/p4dev-results.jsonl` and `p4final-results.jsonl`), so none is affected.

Note (2026-12-02, #771): a row's `lead_usage.output_tokens` is the sum of per-message counts from the lead's stream
(`r5_timeline.lead_stream`, called from `telemetry` in `p4_long_session.py`), and a streamed message's `output_tokens`
is mostly a placeholder, so it is systematically low. Numbers below were counted from the local, uncommitted
`.ccx/eval/p4final-results.jsonl` (16 rows), field by field: `lead_usage.output_tokens` is 23 to 718; the same row's
`lead_result_usage.output_tokens` (this turn's own `result.usage`) is 472 to 12142. `lead_model_usage` is the
`modelUsage` counter of the whole session so far (`lead_result` and `LeadCost.observe` in `p4_long_session.py`), so it can only
be compared directly on turn 1; on turn 2 and later it includes the earlier turns. The four turn-1 rows, `lead_usage`
against `lead_model_usage` (equal to `lead_result_usage` on turn 1): 642/4815, 23/713, 26/591, 574/4337. Which field
holds exact numbers: for the 16 `p4final` rows, `lead_result_usage` (this turn); the 6 `p4dev` rows store no result
usage field at all and cannot be compared; none of the 22 published rows has `lead_summed_usage` (only rows written
after rule v2 do). Who reads `lead_usage`: nothing in p4; `r5.lead_mix` (on r5 result files) uses it to estimate the
token mix for a `--dry-run` price ratio of another lead model, and falls back to `LEAD_MIX_ASSUMED` without data; the
r5 timeline report shows lead `tokens` from the same function (its `usd` comes from the result and is unaffected). No
verdict reads it. Why it is not changed: `lead_stream` is shared with the r5 timeline recompute, so changing it would
change republished r5 numbers, and an existing JSON field keeps its meaning (engineering-standards section 4). Only
comments are added in the code. The next preregistration decides the fix (new p4 rows stop writing `lead_usage`; r5
takes its numbers from `result.usage` / `modelUsage` and treats old files' `lead_usage` as a placeholder).

Note (2026-12-02, #776): a unit that used a native sub-agent is judged `cost_unknown` under the rule that the four
`usage` counters must equal the `modelUsage` counters (`LeadCost` in `p4_long_session.py`): by the code, in
`LeadCost.observe` any difference between `totals` and `expected` makes the check fail, adds the error
"modelUsage counters missing/invalid or differ from summed result.usage", and leaves `lead_usd` as None, so the cost is
booked at the reserve. This is safe by design, not damaged data. Only the `fatnative` arm of the fat-context diagnostic
can meet it: the default arms get no `Agent` tool (`lead_argv` in `r3.py` adds it for `builtin` only; `fat_arms.py`
`with_native_tools` adds it for `fatnative`). None of the 22 published rows (the local, uncommitted
`.ccx/eval/p4dev-results.jsonl` and `p4final-results.jsonl`) mentions a `parent_tool_use_id`, so none used a sub-agent;
the raw lead streams in the local `.ccx/eval/*-artifacts` directories were not rescanned for this note. Not changed
before release: there is no real stream with a sub-agent to check a rule against (sub-agent messages in the stream
probably have placeholder output counts too, as in #771; a guess, not verified on a real stream), and a new unverified
rule is not added. The next preregistration, if `fatnative` enters a formal run, must first take one real unit and
measure the difference between `usage` and `modelUsage`, and whether it equals the sub-agent's usage; then it chooses
between reconciling by that difference and keeping unknown. Until then `fatnative` cost is booked at the reserve.

Retained development replay (same values for all rows and clean rows):

| Metric | self | ccxlong | ccxlong / self |
|---|---:|---:|---:|
| Cost, USD | 0.258323 | 0.397702 | 1.539553 |
| Correct / attempted | 1 / 3 | 0 / 3 | 0 / 1 |
| Median wall seconds | 47.563 | 135.688 | 2.852806 |

Each arm has only three of four preregistered tasks; the unchanged verdict is **Unknown**. Delegation and
one-line acceptance still change together. These partial development results do not support a benefit claim.

The lead authorized updating the shared fake CLI to match native receipts. It now emits cumulative cost
($0.10/$0.20/$0.30/$0.40), cumulative model counters and invocation-scoped usage; its per-invocation charge
remains $0.10. Existing assertions are unchanged. A separate regression checks both arms' cumulative and
invocation fields. The accounting validator and its fail-closed protections are unchanged by this follow-up.
