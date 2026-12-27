- **A follow-up that goes to another agent takes the task along.** When the agent that has the session cannot go on (its ladder climbs to
  another one, its model is gone, today's money for it is used up, also before it starts), the next one starts a session of its own. It was
  sent the follow-up alone ("continue in this session"), now the task as first given, what was asked since and what is changed so far. When
  that task cannot be read any more, only the agent that knows it goes on, and ccx says so.
- **Every further attempt of a run is looked at before it starts when a plan would go on for money**, of the same tool too (one level up, or once
  more), not only of another one. An attempt under way is still not cut off for that.
- **An agent driven over ACP whose usage ccx reads from its log is read while it says nothing, too**, so that `--max-usd`, `--max-tokens` and
  `daily_usd` can stop one that is silent (Refs #1616).
- A run stopped because the record of another cannot be read is told so in the queue and in the API's "needs you" list as well, and a queue
  piece says when the cost of a dropped review is unknown.
- **`quota.avoid_above` takes a share from 0 to 1 only** (Refs #976): 80 for 80 % was kept as it was and nothing was ever over it. One written into
  the file by hand is not gone by either: 0.8 counts then, and ccx says so.
- **A run that waited for its limit does not go on by itself when another branch is checked out in its folder**, also at the same commit:
  somebody works there now. `ccx resume` still does.
