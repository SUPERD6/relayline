- Experimental `ccx run --worktree --from-branch NAME`, `ccx q add --from-branch NAME` and plan field `from_branch`
  start isolated writes at an existing local or remote-tracking branch without fetching. The run records the full
  reference and commit. The push guard stays on, with local push records checked and remotes marked unchecked.
  Acceptance refuses to bring in missing base commits (#2176).
