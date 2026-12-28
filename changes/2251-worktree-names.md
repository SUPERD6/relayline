- Experimental `ccx run --worktree` options `--worktree-dir` and `--new-branch` name a fresh checkout under
  the configured worktree directory. Preview its path, branch and starting commit with `--dry-run` and pass the
  resulting `--confirm-worktree` value to create it. Resume, handoff, undo and cleanup check the named checkout.
  Restarting a step or handing it off after a quota limit stays in its original copy. Undo distinguishes a
  replacement checkout at the same path from another job sharing the original checkout. It rechecks ownership
  before backing up or changing files and stops if the path changes during rollback. `ccx verify` checks one
  commit of the named branch and rechecks both tips before recording a manual merge. Both `ccx q accept` and
  automatic merges recheck each checkout before staging, committing and merging, even in a batch.
  Omitting both options keeps the existing automatic names. Those names are reserved. New branches cannot
  be named `main` or `master`. Tested with local Git and fake agents (#2251).
