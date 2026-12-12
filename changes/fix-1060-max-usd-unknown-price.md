- `ccx run --max-usd` with a model that has no price: the run goes on as before (not stopped), but the receipt now
  carries `max_usd_unpriced` (`cap`, `known_usd`, `unknown_attempts`, `note`) and the recap a note, and
  `--dry-run` shows `max_usd_unpriced` (`cap`, `unpriced`, `note`) when a rung of the plan has no price. Only with a
  cap and an unknown cost; otherwise the output is unchanged (#1060).
- `--max-usd` help says an attempt without a price counts as unknown, not stopped.
- Price for `gpt-6.3-astra` added to the routing priors (standard tier, 8 / 0.40 / 40 USD per 1M tokens; OpenAI
  pricing page, checked 2026-12-12).
