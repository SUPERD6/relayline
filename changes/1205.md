- A run can now be pinned (`Request.pinned`, the first step of #917): ccx then changes neither its agent, model nor
  effort (no quota fallback, capacity switch, escalation, model swap or `strict_escalate` lift) and stops instead. It is
  written to `run.json` and the ledger row, `ccx resume` / `ccx task resume` keep it, and `actual_model` records what
  Claude or Codex reported (empty when it cannot be read). No command sets it yet; other runs behave as before.
  Experimental: not run against the real CLIs.
