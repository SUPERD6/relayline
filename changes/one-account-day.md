- **Changed:** `daily_usd` caps an account, not a name: `deepseek`, `deepseek-codex` and `dsh` use the same key, and cost at
  most one `daily_usd` a day together (before, each had its own, so $1 could become $3). Told by the name of the key's
  variable and the address it goes to, never by the key; `account = "a name"` in the agent's table says otherwise, and
  `ccx agents` lists the others in `daily_usd_shared_with`.
- **Changed:** a run that is billed per token takes its part of the day before it starts, and is stopped after the request
  that uses it up (before, the cap was looked at only before a run started). The part is what the run's own `--max-usd` asks
  for, else at most half of what is left that day, for a review too. What it changed is kept, and `ccx resume` takes a new part.
  An unused part is free again when the run ends or its ccx process is gone; the whole part counts until midnight when a cost
  cannot be told or the agent outlived its ccx. What a run cost counts for the day its last paid attempt ended (before: the
  day the run began). New in a run's record: `day_part`, `usual_cap`; in a ledger row: `day_ts`, `day_lost`.
