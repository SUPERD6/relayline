- **A background run that ends by itself before its sub-agent started leaves a finished record with the reason**
  (#1613): no API key, a used-up `daily_usd`, no model for the tier, a missing input file, an autonomy level that only
  proposes, a crash. `ccx show ID --wait` in another call then says why at once instead of waiting out its whole time
  (540 s by default); after a crash the record also names the log. For `ccx run --bg`, `ccx resume --bg` and a run
  started from `ccx ui`. `--bg --wait` still prints the end of the log and now also the reason in `error`; the notice to
  the lead gives the reason of every refusal. Tested with fake CLIs only.
