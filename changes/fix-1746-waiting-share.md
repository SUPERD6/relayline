- Session start: counting the runs that wait for you on the spot (the cache was over 10 minutes old or the ledger
  changed) now gets 0.6 s of the start hook's 2 s (#1746). Past that, the start shows the last count with the time it
  was taken, and the start summary's process (#1689), which counts after every start, writes the next one. A start
  with no earlier count, or with the process switched off or not started, counts in full as before. Measured on a
  copy of a hub with about 1,260 runs: that count took 0.33 s with a warm disk cache and 2.0 to 2.5 s with a cold
  one, and was the step most recorded hook timeouts stopped in.
