- A `--check` of several lines runs every line and fails with the first line that fails. Before, cmd.exe ran the first
  line only, and a POSIX shell went by the last line, so a failure in another line could count as passed. What a shell
  cannot run that way (in cmd.exe a quotation over two lines, a `%NAME%` an earlier line set) is refused before an agent
  is paid. A check of one line runs as before ([docs/check-shell.md](docs/check-shell.md)).
