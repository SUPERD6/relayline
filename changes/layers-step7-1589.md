- Internal: the last six imports from an earlier layer of ccx to a later one are gone (#1589), so
  `scripts/layers.toml` lists none and no two modules import each other any more. Moved, unchanged: the keys, checks and
  writing of `ccx config set` to the new `ccx/settings.py` (`ccx/config.py` only reads); `tier_spec`, `tier_spec_safe` to
  `ccx/tiermodels.py`; the lock on a run's verdict to `ccx/ledger.py`; `record_run_verdict`, `check_run_verdict` from
  `ccx/queue.py` to `ccx/queuerules.py`; the file with the handoff states to the new `ccx/handoff_receipt_store.py`; the
  test for links on the way to a path to `ccx/gitpaths.py`; `so_far`, what a running attempt has used, from
  `ccx/livecap.py` to `ccx/recover.py`. Behaviour unchanged.
