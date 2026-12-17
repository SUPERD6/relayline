- `ccx run`, `ccx resume` and `ccx config set run.max_usd` no longer take an infinite cap (`--max-usd inf`, `1e999`)
  (#1286): they stop with the message a negative one gets, "must be 0 (no limit) or a positive amount", as
  `ccx way --preset` already did. It meant no limit, which is what 0 says, and wrote `Infinity` into the run record, which
  is no valid JSON. If your settings file has `max_usd = inf` under `[run]`, every `ccx run` now stops with that message:
  `ccx config set run.max_usd 0` keeps the old meaning. 0, positive amounts and the default (0) work as before.
