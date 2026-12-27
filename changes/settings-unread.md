- When the file that says where your hub is (`~/.ccx/config.toml`) cannot be read, no AI is started, whichever way the
  work comes: named or chosen by difficulty, a batch, a discussion, the list, the page, a connected program, a late
  review, or work that goes on by itself; nor is a dry run made. ccx says which file it is and what is wrong with it.
  A hub named with `CCX_HUB` works as before. A program that was started meanwhile, such as `ccx ui`, asks to be
  started again. No setting is changed meanwhile either: `ccx config set`, `ccx roles`,
  `ccx models use`, `ccx ability set`, `ccx autonomy set`,
  `ccx init` and `ccx setup` (without `--hub`), `ccx setup --restore`,
  `ccx skills install --apply`, `ccx sync --apply`.
- `ccx turn`: when a pull of the private message copy fails in a new project, the board's own files are already in
  `.gitignore`.
- A higher spending cap for work that goes on is the person's to give: a job, a pipeline, a queue and its pieces, the
  usual caps of `[run]`, and `--budget` for the job's own sub-agents. The AI you lead with no longer does it; the
  line waits under "waiting for you", or the person check asks where it is on. A lower or a first cap is as before.
- A cap lowered in another window after `ccx q run --max-usd`, `ccx q resume --max-usd` or `ccx resume w-... --max-usd`
  was typed stays, with `--bg` too, and that work does not start until you look again; parts of a split piece go on
  under the lower one.
- `ccx resume` without `--budget` keeps the one the job had, as it does the other caps; `--budget` takes an amount only.
- `--project` with an empty name, or given twice with two names, is refused by every command that takes one, and
  nothing is done.
- A worktree in a folder with rules of its own goes by these too, also when its repository is elsewhere.
