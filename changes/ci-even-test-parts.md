- CI: the test files are dealt to the parts by how long they take (`tests/data/file_seconds.json`), not by name, and
  Windows runs five parts instead of four. Dealt by name, one new test file moved every later one to another part, and
  one of four could get a quarter more work than the average: on a slow machine that took 112 of the job's 120
  minutes. Every test job now prints the seconds of each file, and `python scripts/test_part.py --learn <logs>` writes
  the table anew from them. The first table is from one run of 2026-12-27, each file timed once, on four machines. No
  test is left out and the time limit is the same.
