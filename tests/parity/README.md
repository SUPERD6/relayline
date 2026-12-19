# Comparing two ccx builds

Use Python 3.11+, Git and the sibling `tests/fakes/` scripts. The harness imports neither build.
Run from the checkout, for example:

```sh
python tests/parity/run.py --a /path/to/ccx --b /path/to/other/ccx
python tests/parity/run.py --a '["python","-X","utf8","/path/to/ccx.py"]' --b ccx --case mem-add --case undo
```

In PowerShell 5.1, use a plain executable path or escape the JSON quotes for native commands,
e.g. `--a '[\"python\",\"-X\",\"utf8\",\"D:/work/ccx.py\"]'`.
Use absolute script paths because each invocation gets a fresh working directory.
Omit `--case` to run all cases. Exit 0 means both sides agree and meet their expectations,
1 means a mismatch, failed expectation or run error, and 2 means invalid usage.

Each side starts with a small environment allowlist, private homes and fake agent overrides.
Use trusted executables only. This is process isolation by convention, not an OS sandbox.
The cases use no network. Each child started here has a 30-second timeout.

## Coverage

`coverage.json` maps each nonempty parser path to cases. `blackbox` means the contract is observable
through exit status, streams and files. `mixed` means only part is observable in this setup.
`internal` needs separate tests or a live integration. The class describes testability, not completion.
The root parser has no row, so its probes are filed under `advanced`.

## Extending the harness

- Add a `Case` in `harness.py` with a unique name, argv and an independent expectation. Use `stdin`,
  `seed(root)` for fixtures under the case root, or `prepare` for prerequisite commands on each build.
  A setup run supplies `{run}`. For a refusal, set `safety=True` and check the refused action and state.
  Update the relevant coverage rows. Run the new case twice against the same build and change one output
  on purpose to verify the difference is reported.
- Inspect `run_case(..., raw=True)` before adding a rule. Match just the generated field and valid format.
  Check that missing, malformed or differently typed values and changed surrounding text still differ.
  Preserve line order, whitespace, line endings and JSON spelling. The first differing offset is zero-based.
- Rules cover the case root, ccx version banner, record timestamps, queue addition time, heartbeat,
  durations, process IDs and start times. Run IDs and fake session UUIDs keep distinct aliases in ledger
  order. Generated inbox and handoff dates change, as do the handoff header and its verified document hash.
  The ability cache stamp includes mtimes, so only its 64-hex form is compared. Lock files stay in the
  snapshot, with only the exact derived repository and session lock names mapped to aliases.
- All files below the case root count, including Git files. Compare symlink targets without opening them.
  Non-UTF-8 or NUL-containing files (including SQLite databases) are compared byte for byte.
  Run `python -m pytest -q tests/test_parity_harness.py` for the harness checks.
