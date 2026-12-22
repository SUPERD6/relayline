- **A background run that stops before its sub-agent started always leaves a finished record** (#1613): no API key, a
  used-up `daily_usd`, no model for the tier, a crash. `ccx show ID --wait` in another call then says why at once instead
  of waiting out its whole time (540 s by default); the record names the log. For `ccx run --bg` and `ccx resume --bg`.
  `--bg --wait` still prints the end of the log and now also the reason in `error`. Tested with fake CLIs only.
