- CI: the Windows tests run in four parts at once instead of three, on pull requests and on main. The same part of the
  same commit takes 60 minutes on one Windows machine and 100 on another, and a third of the tests was still going at
  112 of the job's 120. The limit stays, every test file is still in exactly one part (`tests/test_ci_parts.py`), and
  `ci-ok` still waits for every part.
