- Experimental `ccx run --worktree` options `--worktree-dir` and `--new-branch` name a fresh checkout under
  the configured worktree directory. Preview its path, branch and starting commit with `--dry-run` and pass the
  resulting `--confirm-worktree` value to create it. Resume, handoff, undo and cleanup check the named checkout.
  Omitting both options keeps the existing automatic names. Those names are reserved. New branches cannot
  be named `main` or `master`. Tested with local Git and fake agents (#2251).
