- In a git repository with no commit yet, the files a run adds with `git add` (or commits, as the first commit) are
  now in the list the name check and the independent review work from. Before, they were in none: with everything
  staged, no review was started even with `--review on`, and nothing said so (#1232). The snapshot of such a
  repository also keeps a tree of the files git tracked when the run started (`start_tree` in `undo.json`; `ccx undo`
  does not read it), so what was staged before the run and left alone is not counted as its work. `ccx namecheck` by
  hand lists staged files there too.
- A `git diff` that fails is now told there as well, instead of an empty list.
- The review brief names the changed files the name check could not do (how many, the first five and why; not those
  skipped by design), or why it did not run.
