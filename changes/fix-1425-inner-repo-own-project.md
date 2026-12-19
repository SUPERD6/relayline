- A repository of its own inside another project's folder no longer uses that project's queue, message board, memory and
  handoff (`ccx q`, `ccx board`, `ccx mem`, `ccx handoff`). Nothing is moved: what was written there stays in the outer
  project's `.ccx/`; run the command in the outer folder to go on using it. `ccx project init` in the inner repository
  gives it its own context file. Subfolders and linked worktrees find their project as before (#1425).
- A project set to L0 (`.ccx/autonomy.toml`, or its level in the catalog) now also asks before a plain `ccx run` or
  `ccx q run` in any repository inside its folder, one with a `.ccx/` of its own included (#1425).
