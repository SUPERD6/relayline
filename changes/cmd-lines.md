### Fixed
- On Windows, a text of several lines given through `bin\ccx.cmd` (as Antigravity does, from PowerShell) kept its first line only, and
  ccx said that all was well: a handoff lost the rest (#1837). The whole text arrives now, for every command; where it cannot be
  put back for certain (`ccx.cmd` inside a longer `cmd /c` line) ccx does nothing and says so. The `ccx.exe` that pip installs was not affected.
