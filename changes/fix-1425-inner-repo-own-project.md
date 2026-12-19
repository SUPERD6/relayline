- A repository of its own inside another project's folder no longer uses that project's queue, message board, memory and
  handoff (`ccx q`, `ccx board`, `ccx mem`, `ccx handoff`). Nothing is moved: what was written there stays in the outer
  project's `.ccx/`, and `--cwd <outer folder>` (or running there) still reads it. `ccx project init` in the inner
  repository gives it its own context file. Subfolders and linked worktrees find their project as before, and an outer
  project at L0 still asks before a run started inside it (#1425).
