- Experimental: a preset with a docs stage (e.g. the built-in `full`) now runs instead of being refused. The docs
  stage starts only after every stage before it passed; it is handed the task, the plan, what was built (summary and
  files), the diff and the review, all in reference blocks. It may change documentation files only: by default
  `*.md`, `*.rst`, `*.adoc` (not `.txt`), or the docs stage's `paths` (replaces the whole list; paths from the
  repository root, `fnmatch`, a pattern without `/` matches the file name, case ignored on Windows). ccx compares
  `full_tree()` before and after the stage (no rename detection: a rename is its old and its new path); any other
  file changed, added or deleted stops the pipeline, names the files and gives `ccx undo <docs run id> --apply`.
  Changing nothing is `NOTHING_TO_CHANGE`, not a failure. With `--check`, ccx runs the check again after the docs
  stage itself (the stage is not asked to) and writes it on that run's record. `--dry-run`, the start lines and the
  receipt say which files the docs stage may change and which it changed (#917).
- `ccx way --preset`: when ccx itself stops with an error inside a stage's run, that run's cost is counted as
  unknown (the total says "at least"), not as $0 (#917).
