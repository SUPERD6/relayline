- **The same task started twice no longer runs twice at once** (#1588). While a `ccx run` is at work, a second one with the
  same folder, text and choices starts nothing and names the first (`same_task`, `ccx show ID --wait`); `--again` runs it
  all the same. A task that has ended can be given again as before.
