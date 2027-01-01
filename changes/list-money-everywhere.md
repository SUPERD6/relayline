- Fixed: work on a piece of a list that `ccx q run` did not start itself (`ccx resume`, `ccx run --after` or `--carry-on`,
  a late review with `[review] late`) now has the list's money. It does not begin once the budget of the list or the piece is used up, and the message
  says how to raise it; what it costs is added to the piece, once; a part of a split piece goes on with its own share of the cap.
  A late review also waits while its list is stopped.
