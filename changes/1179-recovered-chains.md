- When a resume link is broken, the spending cap still counts the subtotal saved by older versions of ccx.
  The queue stops automatic retries when earlier tries are unknown, including for older review records.
  If `ccx resume` or `ccx run --after` cannot trace a job's origin, it locks the current folder before writing.
  Resume keeps looking for active work past damaged records (#1179).
