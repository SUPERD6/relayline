- Fixed (Windows): a text of several lines given through a `ccx.cmd` kept its first line only, and ccx said that all was
  well: a handoff lost the rest (#1837). From PowerShell, and from a program that starts `ccx.cmd` with the text in
  quotes, all lines arrive now, with any `ccx.cmd`, also one of your own. Where ccx cannot tell for certain it does
  nothing, says so and names other ways: a text of several lines with quotes in it or a `%name%` that cmd.exe fills in,
  where what arrived is not its first line; a line break outside of quotes; ccx inside a longer `cmd /c` line of several
  lines, or called by a batch file that was given some; a line that ends inside a quote. Not always noticed: a text that a
  batch file takes from a variable or from another batch file, or that is pasted into a window, when the quotes in the
  first line of the whole command pair up; a text that was cut before another program started ccx
  (`npm run x -- "one<break>two"`).
