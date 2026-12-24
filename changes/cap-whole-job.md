- `--max-usd` and `--max-tokens` count the whole job: what `ccx resume`, `ccx run --after`, a hand-over and a later review
  spent on it, whichever AI did it. Each command used to get the full amount again. The cap named last stays with the job; one
  from the settings is read anew each time. When it is used up nothing is started, and the message says how much was used
  and how to go on (`--max-usd N`, 0 = no limit). Another task in a finished session, a message and the pieces of a queue
  start at zero, as before. The buttons of the web page offer a cap above what the job has used.
- `ccx task resume` that hands a step to another agent after a quota stop goes on as the same job, with its cap.
- `ccx_run` with `after` no longer gets a new `--max-usd` per call; a lower cap you gave the job yourself holds there too.
  `ccx_show` has `usd_whole_job`.
