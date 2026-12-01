- Fix: the cost estimate (`ae_usd`, the `cost=~$...` in `recap`) priced a Claude Haiku 5.5 request with a very long prompt
  at the flat rate, but Haiku 5.5 charges 5x on every line for a request whose prompt is over 100,000 tokens (pricing
  page checked 2026-12-01). A `--mcp` run that wrote ~490k tokens of cache showed ~$0.10 while the CLI reported ~$0.52.
  The price table gets `long_prompt_tokens` / `long_prompt_mult` for Haiku and `learn.price_usd(requests=)` prices each
  request of the run's own conversation by its own prompt length; other models and vendors are unchanged (#759).
- `recap` adds a note when the estimate and the CLI-reported `cost_usd` differ by more than 25 % and 5 cents. No
  existing field changed meaning; `docs/features*.md` explain where `ae_usd` and `cost_usd` come from and warn that
  `--mcp` can make each request very long.
