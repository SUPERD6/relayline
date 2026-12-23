- Fixed (Windows): a text of several lines given through `bin\ccx.cmd` kept its first line only, and ccx said that all was well: a handoff
  lost the rest (#1837). From PowerShell, and from a program that starts `ccx.cmd` with the text in quotes, the whole text arrives
  now, for every command. Where it cannot be told or put back for certain (inside a longer `cmd /c` line, passed on by another batch
  file, from a variable, a line break or an unclosed quote outside of what ccx can read) ccx does nothing, says so and names other ways.
