- Speed: `ccx stats --summary` and `ccx report` read the price table and the merged config once per report call
  (in memory, through `readscope`; nothing is kept across calls) instead of once per event. A model that is not in the
  price table used to cost a second config read per event, and `summarize`'s one-rung-down estimate priced every lead
  event again. On synthetic data (39,293 events) `collect` went from 81.8 s to 5.5 s and `summarize` from 15.0 s to
  1.8 s; every event and every output is byte-identical (#844, reading the session files themselves is unchanged).
