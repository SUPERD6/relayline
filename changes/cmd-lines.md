- Fixed (Windows): a text of several lines given through `bin\ccx.cmd` kept its first line only, and ccx said that all was well: a
  handoff lost the rest (#1837). From PowerShell, and from a program that starts `ccx.cmd` with the text in quotes, all lines
  arrive now. Where ccx cannot tell for certain (quotes with `&`, `|` or `>` in the text, `ccx.cmd` inside a longer `cmd /c` line of
  several lines or called by a batch file that was given some) it does nothing, says so and names other ways. A text that a
  batch file takes from a variable is refused only when what arrives ends inside a quote.
