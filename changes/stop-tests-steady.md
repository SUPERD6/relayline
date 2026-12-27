- Tests only: three tests that each went red once on `main`. A test's clean-up now also waits for the process of a run that
  was stopped before its sub-agent had started, or that is still stopping: it writes its ledger row after `ccx stop` has
  answered, as before (#2067). `ccx stop --all` is no longer asked to be the one that ended each sub-agent: the run's own ccx
  may be first (#2068). The seven-piece test runs without compiled files, so a check never runs the version before (#2066).
