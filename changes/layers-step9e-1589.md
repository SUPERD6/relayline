- Internal: asking for a fresh quota reading (`probe`, `refresh`, `maybe_refresh`) moved from `ccx/quota.py` to the new
  `ccx/quotaprobe.py`, so `quota` and `learn` no longer import each other; reading which models run in place of the shipped
  ones moved from `ccx/modeltable.py` to the new `ccx/modelswaps.py`, one wrong-way import fewer; `plan` no longer imports `takeover_run` for one constant. Behaviour unchanged (#1589).
