- New: a run whose requests ccx can read (Claude, Codex) records how many tokens it paid for twice, i.e. its
  conversation had already sent them and a later request did not read them back from the cache (`repaid_tokens`; the
  first request after a pause counts too), and how much of a new session's first request was cached
  (`first_cached`). They are in run.json and the ledger, and the token page of `ccx ui` shows the first per run and,
  per agent, as a share of what was sent. Records only: no run behaves differently. Fixes #1592.
