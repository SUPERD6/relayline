- A `--check` result now carries `program_from_task_dir` when the command's first word is a bare program name and the
  task directory holds a same-named file (PATHEXT variants included) that is new, changed or git-ignored since the run
  began (Windows, cmd.exe; run start = `undo.json`'s `base`, else `HEAD`). The recap says so. A label only: `passed`,
  `exit`, `[check] no_cwd_exe` and its default are unchanged (#774).
