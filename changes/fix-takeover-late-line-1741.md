- The takeover notice at session start no longer says nothing when its check runs out of time: it says in one line
  that it did not finish and gives the read-only `ccx handoff --from-transcript <tool> --to <me> --print` to look
  (#1741). This also holds when the whole hook is cut off at its limit during the check, on the lead's path and on
  Antigravity's start hook. The check's own limit goes from 0.5 s to 1 s: measured on a Windows desktop, 0.03 s
  idle and up to 0.32 s with every core busy. A late check is counted in `hook-errors.jsonl` for `ccx doctor`.
