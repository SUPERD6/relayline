- A job whose model you named now goes on with another vendor's agent when its quota runs out: before, `--model` without a
  difficulty never moved and never said why. Whoever goes on is at least as able as the named model (or the one that stood in for it) and thinks at least as
  hard (task-routing's values; an agent they do not rate, Antigravity, takes over what its rows in tiers.toml are good for:
  a model you put in a tier counts as good enough for that tier, and without one the reason names the line to add), also
  after a sudden stop (`defaults.crash_fallback`), where a short task could end up on the cheapest model, and
  when a job with a difficulty or a tier moves because its model is at capacity. A job given `--tier` goes on at that tier even when its size is
  known, and one that had climbed is not sent back to where it began. If the account lacks the next agent's model, another
  one that is as able is used or the run stops and says so; only a job picked by its difficulty may still get a lesser one.
- `ccx resume` goes on elsewhere as well when the quota runs out (with `defaults.crash_fallback` on: after a sudden stop too), with the first task, the follow-ups since and the last
  report. `--no-fallback` is now written into the record and holds for every later resume; older records, which do not
  say, stay with their agent. New: `ccx resume --no-fallback`. A job of a provider (`--provider`) that went on with
  another agent is followed up there, by a resume and by the round that fixes what its review found (naming a
  model of the provider for the resume takes it back): before, the provider was handed the other vendor's model name, and
  the finished job's answer was lost.
- `ccx task resume` after a quota stop: when the agent that takes the step is rated below the one that stopped, the answer
  says so (`weaker`) and how to give the step to a stronger one (#1709).
- A job of a provider's model that you named and no table rates needs that model in a tier of tiers.toml to go on elsewhere:
  otherwise nothing says how strong the next one has to be, and it stays, with that reason.
- When nobody goes on after a quota stop, `quota_no_switch` always says why, in the record, the receipt and the answer of
  the MCP job tools (`not_moved`), each agent with its own reason.
- With `defaults.crash_fallback` on, a quota stop asks every agent that can take work now, not only Claude and Codex.
- An automatic review whose reviewer is out of quota asks the next vendor's reviewer instead of another model on the same
  quota; without one it is `not-run` and says so (not yet with `[review] mode = "tests"`).
