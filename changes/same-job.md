- `ccx run --after RUN --to AGENT "what to do now"` (experimental, fake CLIs only): another agent, or the same one in another
  mode, goes on with a job ccx ran. It stays the same job: it gets the task as first given and what was asked since, keeps the
  label, check, review setting and mode unless you name others, and its review and `ccx undo` cover the work of all its runs.
- `ccx_run` with `after` and another AI (or another mode) goes on that way. It used to start a new job: the first half,
  when nobody had reviewed it, was left out of the review without a word. `before_it` in `ccx_show` names files of the
  earlier parts that the review could not see, because something was committed or edited in between.
- While a run works on a job, another one that may change files is not started on the same job in the same folder, also when a
  different agent did the part in between.
