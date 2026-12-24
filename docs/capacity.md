# Model capacity recovery

English · [中文](capacity.zh.md)

When a failed CLI reports `Selected model is at capacity`, ccx records `kind=capacity`,
separately from exhausted subscription quota, authentication and transport errors.
Only the last CLI error/turn result supplies capacity evidence; earlier recovered errors cannot override
the actual failure. Existing quota, unsupported-model, authentication and environment verdicts take priority.
Recognized error envelopes and explicit CLI error text use the shared quota-signal classifier;
ordinary assistant/tool output and HTTP 429 alone do not establish capacity exhaustion.

This bug fix is enabled by default. To restore the previous retry behavior:

```console
ccx config set defaults.capacity_fallback false
```

Recovery skips already attempted agent/model pairs, including other effort levels for the same model,
and uses the remaining configured ladder first, at most two switches of one agent's own. Then another vendor
goes on, by the same rules as after a quota stop: each vendor has one turn, whatever stopped the one before
(docs/features.md). Each switch starts a fresh session: a model of the same agent gets the original brief, another
vendor in a write job also what was done so far. The caps count the whole job over every switch.
`--no-escalate` removes the remaining ladder; `--no-fallback` disables the additional cross-vendor
fallback as before. Set both to stop after the first capacity error.
An explicit resume/follow-up, and a review's fix round, stop on capacity instead of silently discarding their
conversation, as long as their first agent is at work; once the job has left it, it goes on.
An automatically continued new task may recover, but the fresh session receives a complete task prompt.

Receipts add `capacity_recovery` entries with source/target rungs, `reason=model_at_capacity`, and
`action=switch|stop` (with `why` when an agent could work but none of its models fits, the run is a resume, or its model was named without a difficulty); attempt records add `capacity_stop` evidence. Capacity failures do not mark a
model permanently unavailable, update quota pressure, or count as failures of model ability.
Recovery entries also include `same_vendor`, `from_tier`, `to_tier`, and `tier_upgrade` (null when
the configured tiers are not comparable). Tier upgrades are explicit; `cost_increase=null` makes no
claim about actual prices. Capacity stops break warm lanes, automatic session/seat reuse and merged-task
repair; the UI keeps them open rather than judging the task wrong. Checkpoints retain the existing
`reason=error` contract and record capacity plus the resume command in their note.
Existing commands, options and exit codes are retained. Disabling the setting retains legacy kinds.

Evidence: **engineering check**, synthetic error events and fake CLI subprocesses only.
Real-provider behavior and Windows/Linux/macOS CI are **Unknown**; no live CLI evaluation was run.
