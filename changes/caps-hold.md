- **A daily limit is a number from 0 to 10000 USD** (`daily_usd`, `[run] paid_daily_usd`). With anything else
  nothing starts with that agent (or, for the total, with any billed per token), and ccx and `ccx doctor` name the setting. A price has to be an amount, too, and so has the budget of a piece in a plan;
  a `[subagents] max_usd` that is none falls back to the usual one.
- **What a review had used when it was called off counts towards the cap of the job**, also when the first reviewer had ended and the
  next one had not begun, when the review broke after a reviewer, and when a reviewer does not stop in time (its cost is then unknown).
- **A one-off question to Codex (`ccx ask`) under a cap keeps its session file**: that is the only place that says what it has used so
  far, and `[run] max_usd` goes by it. Without a cap it leaves none, as before; `sessions.archive` looks after it.
- **A queue that goes on by itself waits for its branch** (`run.go_on`): with another branch checked out and a piece open that changes
  files, it waits, `ccx q ls` says for which, and it goes on once that branch is back, also when an answer or a review came
  meanwhile. `ccx q run` goes on where you are.
