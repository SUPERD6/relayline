- Fix: a board message answered in a seat's sub-session (a side answer) no longer zeroes the seat's task count: its
  record keeps `continue_depth` of the run it answers in, so `find_seat` sees the same depth as before the answer and
  the 30-tasks-per-session cap holds (#1105).
