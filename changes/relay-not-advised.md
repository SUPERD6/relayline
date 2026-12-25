- `ccx relay` is marked not recommended (its help, `relay.enabled`, the docs, the `agent-delegate` skill) and is to be
  removed: use `ccx run --carry-on` (experimental), which needs no goal registered beforehand. docs/relay.md says what is
  different. Nothing changes in what the relay does: it stays, off by default, with every
  option (only help texts, comments and docs differ; tests/test_relay*.py and tests/test_cli_surface.py pass unchanged).
