- A project's `.ccx/roles.toml` can only make a run stricter. Of `mode`, `review` and `worktree` it adds what is at least
  as strict as your own default, or as ccx without one; anything looser is not taken. `ccx roles` lists it, and a run that
  would have been different says so on stderr and in its receipt. **If you relied on `review = "off"` or `mode = "write"` in
  a project's file**, give the option on the command line or put it into `<hub>/ccx/tiers.toml`.
- A brief template always carries the task, also when it has no `{task}`; the brief says which file the words around the
  task come from; a template that leads out of the project is not read, and ccx says so.
- A sub-agent that types a yes for the person, or judges work for the lead (`--approved`, `--autonomy`, `--proposal` and
  `--rules-ok` on `ccx run`, `--approved` on `ccx q run` and `ccx q resume`, `ccx q done`, `ccx q decide`, `ccx q add --check`,
  `ccx verify` with `--ok 1`, `--dismiss` or `--sample`, `ccx held --ok`), is refused with exit 2 and told to put the question in its result.
- The docs say what a yes on the command line is: a note of what was said, no proof that it is you.
- When a leading AI's `ccx q confirm` lets the queue spend more than before, or settles whose queue a moved folder has, the
  next session's start tells you. You can use `ccx q confirm` at your own terminal also when ccx cannot tell whether a job
  typed it.
- A job in another container no longer keeps ccx from seeing that a command comes from a job of this machine.
