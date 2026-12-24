- `ccx project prune --apply` no longer removes a worktree that holds files git ignores (a `.env`, say): they were
  deleted with it and nothing said so (#1868). It is kept as `ignored_files` with their names. What a tool makes again
  (`node_modules`, `__pycache__`, a virtual environment, a tagged cache folder and the like) still goes with it.
- `ccx project prune` keeps a handoff whose reader has not really got it: one the session start only counted
  ("... and N earlier unseen handoff(s) omitted"), which was archived as if it had been shown (#1869), and one that was
  asked for an acknowledgement and got none, was answered `blocked`, or was never marked `read`. The reason is under
  `kept`, and `kept_note` says how to let one go. A receipts file that cannot be read keeps them all.
- `ccx project prune` lists the handoffs and reports to archive that are in git under `tracked_by_git`: `git status`
  shows them as deleted afterwards.
