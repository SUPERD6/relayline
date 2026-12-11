- The ledger, `quota.jsonl`, `quota-stops.jsonl`, `improvements.jsonl` (`ccx improve list`) and the hook-timeout log
  stay readable when a line holds a byte that is not UTF-8 (typically a last line cut in the middle of a multi-byte
  character): only that line counts as a damaged record and is skipped (its content is never printed), the other
  records read as before, and `ccx ledger repair` writes every other line back as the bytes it was. `improve list`
  now also skips a line that is not JSON instead of failing (#1000).
- The same readers, and the lead-cost transcript lines and the daily quota notes, cut a log at "\n" only: a record
  with U+2028, U+2029 or U+0085 in its text is no longer read as two broken halves (#1000).
