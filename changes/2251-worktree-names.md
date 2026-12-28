- Experimental `ccx run --worktree` options `--worktree-dir` and `--new-branch` name a fresh checkout under
  the configured worktree directory. Preview its path, branch and starting commit with `--dry-run` and pass the
  resulting `--confirm-worktree` value to create it. Resume, handoff, undo and cleanup check the named checkout.
  Restarting a step or handing it off after a quota limit stays in its original copy. Undo distinguishes a
  replacement checkout at the same path from another job sharing the original checkout. It rechecks ownership
  before backing up or changing files and stops if the path changes during rollback. `ccx verify` checks one
  commit of the named branch and rechecks both tips before recording a manual merge. Both `ccx q accept` and
  automatic merges recheck each checkout before staging, committing and merging, even in a batch.
  A replaced checkout stops the remaining checks and automatic staging. A reply from that run is unverified.
  The queue holds the piece for inspection, including after a restart. New automatic copies also record their
  directory and Git registration for recovery and undo. Old automatic records cannot identify an unmarked
  replacement between commands, but a named replacement is refused. Late snapshots skip a changed copy.
  When the recorded branch has changed, automatic commits and recovery checks stop. Removing an accepted
  automatic copy does not prevent taking its recorded merge back out of the project.
  Cleanup rechecks the checkout, branch and commit before removing a worktree. Earlier run abbreviations such
  as `--worktr` and `--ne` still select `--worktree` and `--new`.
  Omitting both options keeps the existing automatic names. Those names are reserved. New branches cannot
  be named `main` or `master`. Tested with local Git and fake agents (#2251).
