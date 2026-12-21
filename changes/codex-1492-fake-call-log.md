- Tests only: use the same bounded retry when a background fake is still appending to its call log in the
  plain-run and queue autonomy tests. Persistent read errors still fail the test (#1492).
