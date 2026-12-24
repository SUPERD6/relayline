- `ccx project prune --apply` no longer removes a worktree that holds files git ignores (a `.env`, say): they were
  deleted with it and nothing said so (#1868). It is kept as `ignored_files` with their names. What a tool makes again
  (`node_modules`, `__pycache__`, a virtual environment, a tagged cache folder and the like) still goes with it. One
  with tracked files git was told not to look at (`assume-unchanged`, `skip-worktree`) is kept too, for the same reason.
- `ccx project prune` keeps a handoff whose reader has not really got it: one the session start only counted
  ("... and N earlier unseen handoff(s) omitted"; receipts excepted), which was archived as if it had been shown (#1869), and one that was
  asked for an acknowledgement and got none, was answered `blocked`, or was never marked `read`. The reason is under
  `kept` with the `handoff_id` and who it waits for, and `kept_note` says how to let one go. A receipts file that cannot be read keeps them all.
- `ccx project prune` lists the handoffs and reports to archive that are in git under `tracked_by_git`: `git status`
  shows them as deleted afterwards.
- `ccx handoff --ack` given the file's name for a handoff sent with `--handoff-id` answers that handoff; it made a second
  entry beside it. A handoff answered `blocked`, or still waiting for the answer it asked for, is no longer dropped from
  `.ccx/handoff.receipts.json` when that holds more than 500.
