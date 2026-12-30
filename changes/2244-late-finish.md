- When a fix starts during `ccx_decide` with `stop` on the original job, the reply distinguishes a normal finish
  from a stop request or a confirmed stop. Stopping by the job or an answer also keeps the original job's list
  of remaining processes while the fix's record is being updated (#2244).
