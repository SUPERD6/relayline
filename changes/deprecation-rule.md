- A command or option can now be removed, never quietly: its help says "not recommended" and what to use instead, a
  release goes out saying so, the maintainer says yes to the list it is on, and only then a PR removes it.
  `tests/data/cli_deprecated.toml` holds the list, `tests/test_cli_surface.py` checks the steps. The list is empty:
  every command and option is still there and works as before. The commands and options that came with 0.7.0 to 0.8.2
  are now checked too, except `ccx relay` and `ccx report --quota-workspace`, which were decided on earlier, and
  `scripts/freeze_cli.py` adds those of each later release.
