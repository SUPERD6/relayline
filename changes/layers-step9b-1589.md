- Internal: three more circles between modules of one layer are gone, behaviour unchanged. The lock that keeps two ccx
  processes from running one `ccx way --preset` pipeline moved from `pipeline_resume` to `ccx/pipeline_lock.py`, which
  release tag the plugin is pinned to (with its install commands) from `setup` to `ccx/plugintag.py`, and
  `tier_spec_safe` out of `commands.install`, next to `tier_spec` (#1589).
