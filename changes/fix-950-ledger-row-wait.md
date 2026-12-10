- Tests only (#950): the tests that read a background run's ledger row after the run record turned final, or after
  `ccx stop` returned, now wait for the run's own ccx process to exit first: it writes `run.json` and then the row,
  so a read in between found no row.
