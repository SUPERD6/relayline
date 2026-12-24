- A command or option can now be removed, never quietly: its help says "not recommended" and what to use instead, a
  release goes out saying so, the maintainer says yes to the list it is on, and only then a PR removes it. Nothing is
  removed by this change. `tests/test_cli_surface.py` fails when one is missing that is not in
  `tests/data/cli_may_go.toml`, and now also covers what came with 0.7.0 to 0.8.2.
