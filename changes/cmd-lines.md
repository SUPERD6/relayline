- Fixed (Windows): a text of several lines given through a `ccx.cmd` kept its first line only, and ccx said that all was well: a
  handoff lost the rest (#1837). From PowerShell, and from a program that starts `ccx.cmd` with the text in quotes, all lines
  arrive now, with any `ccx.cmd`, also one of your own. Where ccx cannot tell for certain it does nothing, says so and names other
  ways: a text with quotes in it that hold `&`, `|` or `>`, or whose line break is outside of quotes; `^`, `%x%` or `!x!` outside
  of quotes; ccx inside a longer `cmd /c` line of several lines, or called by a batch file that was given some. Not noticed: a text
  that a batch file takes from a variable, or that is pasted into a window, when its first line has an even number of quotes.
