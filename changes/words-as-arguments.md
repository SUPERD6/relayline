- Fixed: names of files and texts reach a program as they are. A name with a blank or a sign in it stays one word where ccx
  writes out a `*` in a `--check` on Windows, and is no longer filled in for a short test name (the error lists the files). A `*`
  is left as written where cmd.exe could not be given the names whole. A board or intake comment goes to `gh` through its stdin
  (`gh issue comment --body-file -`, checked with gh 2.89.0). A `gh` or `codex` that is only a `.cmd` file is refused an argument
  that cmd.exe would read differently, with the way out in the message. The line `--carry-on` gives to copy names a folder beside
  the command when bash and PowerShell would not both read its name as it is.
