- Add experimental one-use `--grant ID` to `run`, `q run` and `q resume` (#1358). At the autonomy gate,
  `--approved` and a person-approved `run --proposal` now record and use a grant for that dispatch.
  A refused ID stops dispatch even when another approval flag is present.
