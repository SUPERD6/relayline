- Tests: two that failed now and then for reasons of their own (#2032, #2033). The repositories that `tests/test_undo_exact.py`,
  `tests/test_undo_landed.py` and `tests/test_project_close.py` read as a whole have git's background maintenance off: it made
  and removed a lock file in `.git` while they were read. In `tests/test_mcp_jobs.py` the answer to a start waits for the record
  of the job (`tests/fakes/mcp_in_no_hurry.py`): on a slow machine it came before there was one, so it named no `own_copy`,
  `reviewer` or cost cap yet. One that has a record and lacks them still fails.
