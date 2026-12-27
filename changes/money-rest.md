- **A quarter of each day's cap is kept for the request on its way** (`daily_usd`, `run.paid_daily_usd`): what a request costs is known only
  when it is over. With 2 USD, runs are stopped and none begins at 1.50. A request dearer than that quarter, or several runs in their
  last request at once, can still go over.
- **A run record that cannot be read counts as all of the day's money** while that run had to do with today: nothing billed per token begins,
  and the message names the run (a damaged one: until midnight). Before, it was left out of the sum with a note.
- **Codex on an account billed per token is read while it works in two more cases:** a one-off question (`ccx ask`), whose session file is now
  kept for that, and a provider with a `CODEX_HOME` of its own.
- **A review that was dropped because the check failed counts toward `--max-usd` and `--max-tokens` within its run too**, and is in the cost on
  the receipt, in the queue's budgets, on the page and the board (Refs #1886); one whose
  cost is not known is said to be unknown.
- **An agent that reports its usage only at its end says so when it starts, also when only a day's cap holds it** (`daily_usd` in the note of
  `max_usd_late`). The manual names what is not held while it works.
- `[pay_per_token] <agent> = false`, or anything else that is no table, is refused with what to write.
