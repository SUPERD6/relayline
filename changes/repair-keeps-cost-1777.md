- `ccx repair --apply` keeps a run's known cost when the price of its model can no longer be read: the run is left as it
  was and counted in `skipped_runs`. Before, its cost was replaced with nothing (#1777).
