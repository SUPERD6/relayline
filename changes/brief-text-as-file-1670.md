- Text given where a file belongs, as in `ccx run --brief "do it"` (read as `--brief-file`), now ends in one sentence that
  says so, not in a traceback, and with `--bg` before anything is started (#1670). The same for `--user-task-file`,
  `--question-file`, `--context-file`, `ccx handoff --file`, `ccx inbox --file`, `ccx q add --plan` and `ccx batch`.
  A `--user-words-file` that cannot be read still does not stop the run, but stderr says that the words are missing.
