- `ccx agents --now` says how much quota is left and when it resets ("weekly quota 36% left, resets 12-26 17:33") instead of
  a bare share, names Antigravity's two quotas in words instead of `3p`, and shows a tool that cannot run without a chosen
  model as "no model set" instead of "not usable". Below it stands how to set one, and for Antigravity that it also takes
  work on the account's own model. In `--json` `used` and `usable` are as before; a row without a model has `set_model`
  (how to choose one), and an outdated reading in `quota` has `old`.
- `ccx agents --now`: when a run was stopped by the five-hour limit and your own conversation then met the weekly one, the
  tool stays out of quota until the weekly window resets (when that time is not known: as long as a reading counts), not
  only until the five-hour one does (#1664).
