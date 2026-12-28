- `ccx_decide` with `stop` and the id of an answered question now reaches the active fix after the job's late
  review. The reply distinguishes how the fix ended from any processes it left running. If a question finishes
  on its own during a stop, the reply distinguishes that from an earlier stop of the work it asked about (#2057).
