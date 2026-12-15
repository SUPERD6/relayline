- Fix: a run.json whose `attempts` is not a list of objects (a number, a string, an object, or a list with items that
  are not objects: hand-edited or damaged) no longer makes `ccx show` of that run (also `--full` and `--wait`) end in a
  traceback, and the sweep that `ccx stats` / `ccx show` / `--wait` run first now closes such a dead run as
  `interrupted` with its ledger row, instead of leaving it `running` (or `interrupted` without a row) after claiming
  `final.lock`. Its attempts are read through one helper, `ledger.attempts_of`: a value of the wrong shape counts as no
  attempts, an item that is not an object as no attempt, the rest as before (#1140).
