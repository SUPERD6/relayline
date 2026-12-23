- Internal: `ccx/delegate.py` keeps running a job; what a run says when it is over (`compact`, `recap`,
  `human_summary`, and `evidence` from the review pipeline) is now in `ccx/receipt.py`, and telling a broken machine
  from a failed task in `ccx/envfail.py`. The old names still in use stay importable from `delegate`. Behaviour
  unchanged (#1589).
