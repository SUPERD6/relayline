- Internal: small functions that sat in a later layer than their callers moved to where they belong, behaviour unchanged:
  numbers, tokens, billing weights and a record's attempts into the new `ccx/metering.py` (from `ledger` and `leadcost`),
  the reading of Claude Code's own files into `agents/sessions_claude.py` (from `context` and `recover`), the subscription
  ladder into `tiermodels`, and the launch receipt and the same-process check into `runners`. A name nothing in
  this repository imports from its old module any more is only at the new one (`bind_receipt`, `claude_stream_floor`,
  `STATE_KEEP`, and private helpers such as `recover._claude_partial`). Eight wrong-way imports fewer (#1589).
