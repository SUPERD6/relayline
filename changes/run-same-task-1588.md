- **The same task started twice no longer runs twice at once** (#1588). While a `ccx run` is at work, a second one with
  the same folder, text, agent, model, mode and check (the full list is in docs/features.md) starts nothing and answers
  with the first (`run_id`, `state: running`, `same_task`); `--again` runs it all the same. Once the first has ended the task can be
  given again as before.
