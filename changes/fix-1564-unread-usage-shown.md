- A run whose usage could not be read is no longer shown as 0 tokens or $0 (#1564, #1769). The receipt's `tokens` are
  null (or the known part) with `usage_unread` beside them, `recap` says `cost=unknown` or `cost=~$0.0026 + unknown`,
  and `cap_used` counts such attempts in `unknown_attempts`. `ccx stats` leaves them out of its averages and counts
  them in `usage_unread_runs`; the page says "usage not read". This holds for every CLI: an attempt that answered but
  whose output or prompt tokens came out as 0 (a field Claude Code, Gemini, dsh or Antigravity renamed, say) is taken
  as not read. A failed attempt that reports zeros keeps them.
- What a success costs (`ccx report`, `ccx stats`, the tokens page) comes from the runs whose cost is known, and is
  empty when there is none; before, an unread run counted as a free one and made it lower. `ccx report`'s page, the
  board's "finished" line, `ccx ui`'s runs, months, tasks, discussions and totals, `ccx pipeline` and `ccx report
  --daily` say "unknown" (or "$0.0100 + unknown") instead of $0. `ccx q` answers `spent_usd: null` with
  `spent_unknown_pieces`, a discussion has `usd_unknown`, and the MCP `ccx_show` leaves `usd` out and gives
  `steps_without_price`.
- The routing skill no longer learns a price from an attempt whose cost is only partly known.
- `ccx report` made up a saving, and `ccx trial` a cheaper hand-over, from a run whose cost is unknown, as if it had
  been free; such a run is now left out of both.
