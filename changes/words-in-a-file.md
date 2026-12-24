- Added: `ccx say` and `ccx reply` take `--file FILE` for the message, as `ccx handoff` does; text on the command line together
  with `--file` is an error. stdin works as before. No command or option is removed; `--f`, which argparse took for `--from`, now
  has to be spelled `--from` or `--fr`.
- Changed: where the skills, a result's hints and the board give an agent a command that takes text of any length, the text is in a
  file (`--brief-file`, `--question-file`, `--file`, `q add --plan`). One plain line of its own can still stand on the command line.
