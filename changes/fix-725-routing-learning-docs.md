- docs: `docs/features.md` (and the zh copy) no longer contradict themselves on whether routing learns from runs. A run
  with a difficulty that ends in a definite failure or a checked success updates `ccx/routing-state.json`, so it can
  change later picks; the ledger and the `ccx ability` evidence do not steer routing. No code change, no command or
  option removed (#725).
