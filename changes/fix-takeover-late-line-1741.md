- The takeover notice at session start no longer says nothing when its check runs out of time: it says in one line
  that it did not finish and gives the read-only `ccx handoff --from-transcript ... --print` commands to look, each
  ready to run (#1741). For the tool's own earlier conversation the command passes over the one just started with
  the new `ccx handoff --skip-session ID` (repeatable), so it reads the earlier one. This also holds when the whole hook is cut off at its limit during the check, on the lead's path and on
  Antigravity's start hook. The check's own limit goes from 0.5 s to 1 s: measured on a Windows desktop, 0.03 s
  idle and up to 0.32 s with every core busy. A late check is counted in `hook-errors.jsonl` for `ccx doctor`.
