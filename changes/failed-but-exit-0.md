- Fixed: a `--check` whose report says that a test failed no longer counts as passed because the command ended with exit
  code 0. `pytest -q | tail -5`, `... || true` and `...; echo done` end with the exit code of what comes last, so ccx
  recorded "passed" and the run as done. Such a check is now `unconfirmed`, with the line that says so: the work is kept,
  it does not count as done, and somebody looks. When only the check after the merge of `ccx q accept` reports the failure, an
  earlier review does not let the work in. `ccx` also knows more forms of a failed report (playwright, ava, bun,
  deno, nextest, phpunit, ctest and others). See docs/check-counts.md.
