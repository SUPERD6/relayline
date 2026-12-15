- `ccx verify --sweep` (also run quietly at start-up) records "probably right" only for runs with a passing check
  that ccx ran and a review that passed, was skipped or was not required. A sub-agent's free-text self-report is
  shown but is no evidence: a run whose self-report says tests failed no longer gets a probable positive verdict,
  is not learned as a success and does not close its session on that text. Runs with a weak check (tests the
  sub-agent edited), an unfinished review, a `ccx stop` or a `--max-usd` stop are also left for the person.
  Old verdicts and `ccx verify --ok` are unchanged. New read-only `ccx/assessment.py` (`assess`, `check_status`,
  `review_status`, `positive_self_report`) keeps execution, delivery, check, review and decision apart. Refs #1134.
