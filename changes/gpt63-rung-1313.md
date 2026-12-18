- `gpt-6.3-astra` is now a rung in the task-routing table (xhigh and max, priced at its own price), so automatic picking
  can choose it, and `security.allowed_models` lists that leave only it still get a pick instead of a refusal (#1313).
  It is not a default: `config/tiers.toml` is unchanged, and with no measurements it gets `gpt-6-astra`'s ability
  number and sits after it, so climbs reach `gpt-6-astra` first; only a price comparison at the same odds can pick 6.3.
- Escalation chains in `task_routing.py` now step to a strictly stronger rung, so a sibling model of equal strength is
  not counted as a second chance (it would have turned "split this task" advice into "likely done").
