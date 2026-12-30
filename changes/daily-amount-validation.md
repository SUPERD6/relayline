- **Fixed:** A missing `[run] paid_daily_usd` or a numeric zero still means no shared daily cap. Invalid values,
  including `false` and quoted numbers, now stop pay-per-token work and name the setting to correct even
  when a reviewer has no individual limit. Restoring paid work requires the same approval as raising a cap.
  Changing another setting keeps that stop until `[run]` is repaired, and a backup is restored only after that.
  `ccx config get` and `list` explain an invalid total. `ccx agents --now` marks affected tools unavailable.
