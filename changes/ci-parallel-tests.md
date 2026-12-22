- CI: every test job runs its test files side by side, one pytest worker per core (`scripts/test_part.py --workers auto`,
  pytest-xdist), instead of on one core of four. The same tests run: the ones that hold the code to a few seconds of real
  time are marked `serial` and run on their own afterwards in the same job, and the job passes only when both runs do.
