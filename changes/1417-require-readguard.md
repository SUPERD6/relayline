- CI now accepts a skipped `readguard-exec` job only when the plan explicitly says the check is unnecessary.
  A requested check must succeed before `ci-ok` passes (#1417).
