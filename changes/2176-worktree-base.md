- Experimental `ccx run --worktree --from-branch NAME`, `ccx q add --from-branch NAME` and plan field `from_branch`
  start isolated writes at an existing local or remote-tracking branch without fetching. The run records the full
  reference and commit. The push guard and read-only remote main checks stay on. File preflight uses the selected
  commit. Acceptance refuses to bring in missing base commits (#2176).
