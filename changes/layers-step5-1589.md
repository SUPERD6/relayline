- Internal: small functions that sat in a later layer than their callers moved to where they belong, behaviour unchanged:
  numbers, tokens, billing weights and a record's attempts into the new `ccx/metering.py` (from `ledger` and `leadcost`),
  the reading of Claude Code's own files into `agents/sessions_claude.py` (from `context` and `recover`), the subscription
  ladder into `tiermodels`, and the launch receipt and the same-process check into `runners`. Wrong-way imports: 40 → 32
  (#1589).
