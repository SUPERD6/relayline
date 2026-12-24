- A run that made the earlier tests pass from outside them is shown like one that edited a test (`edited_tests`), and
  reviewed: a changed line in `pytest.ini`, `pyproject.toml`, `conftest.py`, `package.json`, `jest.config.*` and the
  like that chooses which tests run or what counts as a failure, or a skip, xfail or `.only` that switches off a test
  that was there, one in a new test file included. Before, only removed or changed lines in the test files counted. A
  changed pytest settings file also counts as a changed or new basis of the check. It is shown for a person to judge,
  not failed: the queue and `q accept` go by the same evidence as before, so a task that asks for such a change still
  settles. `skipif` and new tests that skip themselves are left out; a Makefile, a CI file and a changed entry of a
  list over several lines are not seen.
