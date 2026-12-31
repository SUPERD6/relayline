- CI: the Windows tests run in two parts at once (`scripts/test_part.py 1/2`, `2/2`; three since #2012), because the
  whole suite took 95-113 of the job's 120 minutes and one run was cut off at the limit with every test passing. Every
  test file is in exactly one part (checked by `tests/test_ci_parts.py`); Linux and macOS each ran it whole until they
  got two parts of their own, and `ci-ok` is still the required check (#1192).
