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
The cases use no network. Each invocation has a 30-second timeout. On timeout the harness ends
the private Windows job it put the program in, or on POSIX every process that descends from it (also in another
session). One in another session whose parent had already ended is not found.

## Coverage

`coverage.json` maps each nonempty parser path to cases. `blackbox` means the contract is observable
through exit status, streams and files. `mixed` means only part is observable in this setup.
`internal` needs separate tests or a live integration. The class describes testability, not completion.
The root parser has no row, so its probes are filed under `advanced`.

## Extending the harness

- Add a `Case` in `harness.py` with a unique name, argv and an independent expectation. Use `stdin`,
  `seed(root)` for fixtures under the case root, or `prepare` for prerequisite commands on each build.
  A setup run supplies `{run}`. For JSON, specify the fields and exact typed values. Lists match in
  order, a singleton tuple asks for a member, and plain text matches a whole line.
  A write needs a `file` expectation on a changed file (last record for JSONL). `Outcome.before`
  is the snapshot after setup, just before the tested command. `STATE_NOT_CHECKED` is empty.
  Refusals (`safety=True`) require unchanged files. Only `run-unapproved` expects a new, validated
  Codex readiness cache because routing checks availability before the approval gate.
  Update the relevant coverage rows. Run the new case twice against the same build and change one output
  on purpose to verify the difference is reported.
- Inspect `run_case(..., raw=True)` before adding a rule. Match just the generated field and valid format.
  Check that missing, malformed or differently typed values and changed surrounding text still differ.
  Preserve line order, whitespace, line endings and JSON spelling. The first differing offset is zero-based.
- Rules cover the case root (in JSON only where it is escaped as JSON needs; text that is no JSON gets other marks), ccx version banner and heartbeat.
  `_rules` selects fields by file, record shape and parent. For example, seconds in run attempts
  and ledger measurements may change, while configured timeouts compare exactly. Process identities
  belong to run records and final locks. Run IDs and fake session UUIDs keep distinct aliases in ledger
  order. Inbox and handoff dates are bound to existing files, including handoff headers and verified
  document hashes. Only the ability cache stamp for a known run is checked by 64-hex shape because
  its inputs include mtimes. Lock files stay in the snapshot, with only the exact derived repository
  and session lock names mapped to aliases.
- All files below the case root count, including Git files. So do folders, also empty ones, and the type and
  permissions of every entry (`Outcome.tree`; on Windows only the read-only flag). Symlinks and Windows junctions have typed
  entries with the link target. The snapshot never descends into those targets.
  Non-UTF-8 or NUL-containing files (including SQLite databases) are compared byte for byte.
  Run `python -m pytest -q tests/test_parity_harness.py` for the harness checks.
