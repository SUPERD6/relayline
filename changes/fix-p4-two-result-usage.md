- Eval (`p4_long_session.py`): a unit whose `claude -p` run took a second turn after background work finished prints two
  `result` events; the cost check compared only the last turn's `usage` with the session-cumulative `modelUsage` and
  marked such units `cost_unknown`. The four usage counters are now summed over all `result` events of the invocation
  (`lead_result`), still compared for exact equality; any non-integer counter or a different session id stays unknown.
  Rows already written are not edited; `--recompute` with `--artifacts-root` re-reads the streams (#662).
