- A run whose usage could not be read is no longer shown as 0 tokens or $0 (#1564, #1769). The receipt's `tokens` are
  null (or the known part) with `usage_unread` beside them, `recap` says `cost=unknown` or `cost=~$0.0026 + unknown`,
  and `cap_used` counts such attempts in `unknown_attempts`. `ccx stats` leaves them out of its averages and counts
  them in `usage_unread_runs`; the page says "usage not read".
- `ccx report` made up a saving, and `ccx trial` a cheaper hand-over, from a run whose cost is unknown, as if it had
  been free; such a run is now left out of both.
