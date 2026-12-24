- **Changed:** `[run] max_usd` holds every job, whichever command or connection starts it: `batch`, `q run`, `way` without
  `--preset`, `task resume` and `discuss` did not read it (shipped value still 0 = no limit, so nothing changes until it is set). It is
  what a job's tokens would cost at API prices; a subscription is not charged for them. `--max-usd` for a job still wins.
- **Added:** `[run] paid_daily_usd` (0 = none): real money, one amount a day for all agents billed per token together, beside each
  account's `daily_usd`. A run at work is stopped when it is used up, its changes kept. `ccx agents` shows it.
- **Added:** `ccx q run --max-usd USD`, the cap of each piece it starts.
- **Changed:** a queue piece that has used up its cap is `blocked` and waits for a person instead of being tried again with the full
  amount; all its runs count. `ccx q run --retry ID --max-usd N` goes on with it.
- **Changed:** an MCP entry without `--max-usd` uses `[run] max_usd`, or $2 while that is 0; `config` no longer writes the 2 into the
  entry. Entries that have a number keep it.
