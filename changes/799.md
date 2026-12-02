- Security (Windows): `skills/task-checkpoint/scripts/checkpoint.py` sets `NoDefaultCurrentDirectoryInExePath=1` in its own
  process at the start of `main()` (the caller's own value is kept), so a bare `git` is no longer looked for in the
  current directory, usually the task folder, first: a `git.exe` planted there used to run instead of the real one when
  the variable was not set. Other platforms and all output are unchanged (#796).
