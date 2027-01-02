- Changed: work that made its own check pass by changing the check is no longer called done. When a run changed or deleted a file
  that was there before and that the `--check` command runs (`check.py`, `tools/check.sh`, the `scripts` in `package.json`, a `Makefile`,
  pytest's settings and `conftest.py`), ccx runs the command once more in a copy with the old version of it (for pytest also without the new tests). It passes: done, as before.
  It does not: the work is *not verified*, with the name of the file, until somebody who looked accepts it, whoever reviewed it, also when the work goes on in another run and the one
  that changed it was stopped before its check. It cannot be run there:
  the check is `unconfirmed`, and a review by another company that passed is enough; the reviewer is told of the file. It is no failure, nothing is done
  again, and no AI is asked. There is no switch. See docs/check-counts.md.
