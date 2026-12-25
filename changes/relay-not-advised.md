- `ccx relay` is marked not recommended (its help, `relay.enabled`, the docs, the `agent-delegate` skill) and is to be
  removed: use `ccx run --carry-on` (experimental), which needs no goal registered beforehand. docs/relay.md says what is
  different. Nothing changes in what the relay does: it stays, off by default, with every
  option (the change touches no option and no relay logic, only help texts, comments, docs and the skill;
  tests/test_relay*.py and tests/test_o3_final_review.py pass unedited).
