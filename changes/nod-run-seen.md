- Queue: your yes covers the run you looked at, and no later one. When the work of a piece went on (`ccx resume`)
  before or after your yes, `ccx q run --gate` does not start what waits for it until you say yes to that last run,
  also while that run is still at work. `ccx q done` and `ccx verify` say which run the yes is written down for and
  which one nobody has looked at yet; `ccx q ls` says the same with the command. `ccx q accept` does not merge such a
  piece, with or without `--gate`. A piece that nobody said yes or no to is now taken in by what its last run shows
  (its check, its review), not by its first run, and the answer names the run that nobody looked at. When the first
  run was cut off, `ccx q done` is for the run that went on and ended. Work of another piece, and an answer that
  changed nothing, do not touch your yes.
- `ccx q accept` merges the repair of a piece that was merged before, once you said yes to the repair. It used to say
  "already accepted (merged)" and left the merge to you. `ccx undo` still finds the merge of each run.
- The commands that ccx suggests for going on after a spending limit or a stop now name the run they are for 
  (`ccx q run --retry q3 --if-run RUN`). Pasted later, or in another project, where that number is another run, they start
  nothing and change no limit. `--if-run` is optional; without it `--retry` works as before.
- The page no longer suggests "raise the limit and try again" as a command when no queue, or more than one, has that
  run as its stopped piece: it says so and leaves the choice to you.
