- `ccx run` / `ccx show`: when Codex's usage-limit error says "try again at <Mon> <d>th, <yyyy> <h:mm> AM/PM", that
  time (read in the machine's time zone) is now `quota_stop.resets_at` and the attempt's `retry_after`, as epoch
  seconds like Claude's. Any other wording, or a date without a clock time, still leaves it empty. `quota_stop.text`
  no longer cuts that sentence off after the year (#1190).
