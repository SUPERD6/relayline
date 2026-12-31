- `ccx config set worktree.location FOLDER` (the full path of a folder that is there) puts new worktrees in a folder of
  your own, for all projects. `sibling` stays the default. Experimental `ccx run --worktree --branch START` says what the new
  branch's name starts with (`team/` gives `team/<run id>`); without it, `ccx/<run id>` as before. `--dry-run` now shows
  the folder, the branch and the starting commit. Merging, `ccx undo`, `ccx project prune` and `ccx project close` know
  these worktrees and branches, also after the setting was changed (#2251).
  While that folder is away, locked or read-only, a list stops with its pieces still to do and nothing counts as failed.
- `ccx project close` now sees a run at work in a worktree behind a `.ccx/worktrees` that is a link out of the project (#1949).
