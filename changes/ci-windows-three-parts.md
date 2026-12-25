- CI: the Windows tests run in three parts at once (`scripts/test_part.py 1/3`, `2/3`, `3/3`), on pull requests and on
  main: with two, a part took up to 118 of the job's 120 minutes and one was cut off with nothing red. The limit stays,
  every test file is still in exactly one part (`tests/test_ci_parts.py`), and `ci-ok` still waits for every part
  (#2012).
