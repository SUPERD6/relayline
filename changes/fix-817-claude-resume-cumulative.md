- Fix (#817): a resumed Claude session reports the whole session's `modelUsage` / `total_cost_usd`, and ccx booked each
  attempt's report as its own, so every later link counted the earlier part again (a real three-link chain: 2.1 to 2.5
  times the CLI's last total). Before an attempt that resumes a Claude session, ccx reads the session's last
  `cost-state` line from its transcript and subtracts it afterwards, so `usage`, `cost_usd`, `ae_usd`, `--max-usd`, the
  receipt, the ledger, reports and routing learning see only the attempt. Not subtracted (numbers as before): no
  readable `cost-state`, any field smaller than the earlier total, `--fork`, another session id. Non-resumed Claude runs
  and every other agent are byte-identical; no command, option or field removed or added. Old ledger rows are not
  rewritten. See `docs/features.md` "Where a run's cost figure comes from".
