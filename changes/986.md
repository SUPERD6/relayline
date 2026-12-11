- `ccx config set delegate.user_words false` and `ccx config set review.contract_diag false` stored `true` (any
  non-empty text did), so turning either one off turned it on. Both now read `true/on/yes/1` and `false/off/no/0` like
  the other on/off keys and reject anything else. Saved settings are not rewritten: if you ever ran either command with
  `false`, `off`, `no` or `0`, your settings file holds `true`; run it once more. (#975)
