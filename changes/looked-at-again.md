- The cap of a job counts all of its runs also when the run that goes on has a label that looks like a piece of the list.
- A recorded yes to `ccx q run` or `ccx q resume` is for the `--max-usd` it was given with; with another amount it is refused.
- `ccx q budget USD`, when it did not raise the limit as ccx looked, is held to that when it is written: if the limit went down
  meanwhile, nothing is set and ccx says so.
- `ccx run --project` reads the rules on approval in the folder it is to work in as they are now: also those that only a worktree
  has, or that were written since the last scan.
- `ccx board --sync` puts the board's files in `.gitignore` before it writes one, also in a clone where nobody posted yet.
