- `ccx_decide` with `stop` and the id of an answered question now reaches the active fix after the job's late
  review. The reply shows the fix's progress while it runs. Once it ends, the reply keeps the answer's author,
  summary and cost and reports how the fix ended separately from any processes left running. If a question ends
  on its own during a stop, the reply distinguishes that from an earlier stop of the work it asked about (#2057).
