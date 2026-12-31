- A new worktree can bring along what git leaves out of it and the project's tests need. The project names it in
  `.worktreeinclude` in its top folder (`.gitignore` syntax; Claude Code reads the same file); without that file nothing
  changes. `node_modules` and Python virtual environments are linked, so removing the worktree leaves the originals; small
  files are copied; what may hold a key is left behind. What was named but not brought is printed, told to the sub-agent
  and kept on the receipt as `not_brought`. The clean copies of `[check] baseline` and `sensitivity` get the same, so
  they can say something about a project with dependencies. Experimental: tried with stand-in AI tools only. (#1600)
