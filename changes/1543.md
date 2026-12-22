- **Antigravity needs no hand-written model** (#1539): `ccx run --to antigravity "task"` (also `ask`, `discuss`, a role,
  `selftest`) runs on the model the account is set to and shows it as `default/default`. `--model` and `[tiers.*]` rows
  still win; `security.allowed_models` lets it through only as `antigravity:default`; ccx still never picks Antigravity by
  itself without a tier row.
- **Antigravity is driven over ACP** (Agent Client Protocol, `agy acp`; #1539, experimental, the shipped setting of the new
  `[acp] agents`). ccx answers every permission request itself and always with a refusal, then lets the agent finish what
  is left, where `agy` on its own flags ends the turn with an empty answer. `ccx config set acp.agents ""` goes back to
  the flags. ccx's own client, no new dependency. Run on Linux with the real `agy` 1.6.2 against a stand-in for the model;
  not yet with an account or on Windows ([docs/acp.md](docs/acp.md)).
- `tests/test_adapter_contract.py` asks the same questions of every way ccx drives an agent, and
  `scripts/compare_ways.py --yes` runs one small task and one stopped run through both ways and prints them side by side.
- Fixed: an Antigravity run on its own flags reported its session id only at the end, so a run killed midway could not
  be resumed; and a refusal that ended the run with status `SUCCESS` now says what was refused.
