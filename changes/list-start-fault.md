- `ccx q run`: a piece that goes on in its conversation keeps it when its start fails before its run was written down, so
  before an AI was asked (a lock held too long, a file that cannot be read for a moment). It still counts as a try; before,
  the piece was done again from the start. Only for the first failure of a piece: after that it begins anew, as it does
  with a `queue_failure_limit` below 3 (#2145).
- `ccx q run --retry`: a piece that had been given up and whose new start fails at once is given up again; before, it stayed
  `doing` with nobody at work on it (#2146).
- `ccx q run`: a piece that is not started because somebody else is doing the same task right now says what to do: wait
  for that run, then give the same command again. Before, it named `ccx run --again`, which leaves the piece open.
