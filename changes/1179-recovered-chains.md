- When a link to an earlier run is damaged, reviews warn about missing context and undo reports where it stopped.
  Resuming a write checks for other writers and locks the folder if the job's origin is unclear.
  A single verified exit cannot clear earlier attempts. A previously checked absence of job restrictions
  survives a missing parent, but unknown restrictions still stop a retry before it uses another attempt (#1179).
- The queue keeps a stopped task's unsent follow-up and holds work on overlapping files while an answer or partial
  result is pending. It stops automatic retries if the attempt count is incomplete. Recorded costs still count
  toward the cap, and an incomplete history leaves the total marked unknown (#1179).
- After two busy verdict locks prevent a queue resume from starting, a fresh attempt still checks
  the original job's limits. An unsent prompt cannot replace that job's record (#1179).
