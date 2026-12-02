- A check whose first word is a bare program name that is not on PATH (on Windows cmd.exe also not in the task
  directory) and that then fails is `check_broken` ("check program not found: <name>"), not `check_failed`: no climb
  up the ladder, no review, the lead is told to fix the check or PATH. Paths, quoted words, `VAR=x prog`, shell
  builtins and cmd.exe internal commands, commands with `|`, `||`, `&` or `;`, missing modules and a program found on
  PATH whose tests fail keep `check_failed`; POSIX sh and Git Bash must also exit 127 (cmd.exe's "not found" is exit 1
  in the system's language). Refs #827.
