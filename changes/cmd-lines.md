### Fixed
- On Windows, a text of several lines given through `bin\ccx.cmd` kept its first line only, and ccx said that all was well: a handoff
  lost the rest (#1837). From PowerShell, and from a program that starts `ccx.cmd` with the text in quotes, the whole text arrives
  now, for every command. Where the rest cannot be put back for certain (`ccx.cmd` inside a longer `cmd /c` line or called by another
  batch file, a line break outside of quotes) ccx does nothing and says so.
