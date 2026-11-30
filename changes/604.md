- eval(p4_long_session): new `--interference-policy record` (default `stop`, behaviour unchanged), with required
  `--min-clean-share` and optional `--max-consecutive-interfered`. Outside work seen between units marks the rows it
  overlapped (`env_clean=false`, the process in `interference`) and the run goes on; it stops when the clean share can
  no longer reach the threshold or too many rows in a row were interfered with. Other environment problems still stop.
  `summary` and `unified_summary.py p4` add an `interference` block (primary = `env_clean` rows, sensitivity = all
  rows). `docs/engineering-standards*.md` say how a new preregistration may use it (Fixes #603).
