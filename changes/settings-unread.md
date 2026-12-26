- When the file that says where your hub is (`~/.ccx/config.toml`) cannot be read, no AI is started, whichever way the
  work comes: named or chosen by difficulty, a batch, a discussion, the list, the page, a connected program, a late
  review, or work that goes on by itself; nor is a dry run made. ccx says which file it is and what is wrong with it.
  A hub named with `CCX_HUB` works as before. A program that was started meanwhile, such as `ccx ui`, asks to be
  started again. `ccx setup` (without `--hub`), `ccx setup --restore` and `ccx sync --apply` change nothing
  meanwhile.
- `ccx turn`: when a pull of the private message copy fails in a new project, the board's own files are already in
  `.gitignore`.
