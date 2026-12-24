- Codex runs started with `codex exec` from inside the Codex desktop app (ccx's own sub-agents among them) carry the
  app's originator; ccx now also goes by `source: exec`, so `ccx handoff --from-transcript codex`, the takeover notice at
  session start, `ccx now`, `ccx ui`, `ccx send --to codex --list` and the default target of a board message to Codex
  (which could deliver into a ccx sub-task) no longer take them for the person's main session, and their turns no longer
  feed memory suggestions as the person's own words (#1537).
