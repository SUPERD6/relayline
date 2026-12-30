- Test review checks the configured agent and model against job exclusions, all writers, read-only access, allowed
  models and budget. A subscription agent named with its model can review even without a T1 entry or any automatic
  candidates. The page no longer turns an automatic choice into `--reviewer`. An ineligible selection stays
  Unknown without asking another agent.
  A provider name cannot reach another agent as part of a model name. An excluded reviewer saved for later review
  calls for a manual check even when out of budget.
- **Fixed:** A plan from the page asks to be looked at again when the review mode changed since it was shown, and its first
  run keeps the job's exclusions in every review mode. A reviewer the page picked to keep others out no longer counts as
  named in a later review or continuation. `ccx ui` no longer names a test reviewer that was never asked.
