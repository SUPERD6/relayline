- `ccx stats`, `ccx stats --summary` and `ccx report` no longer stop with an error at a run in the ledger that lacks a
  field (written by another version, or edited by hand). They leave it out and say how many they did not count, as this
  month's figure in `ccx ui` does (#1895).
- `ccx init` no longer puts back the format number of a hub that a newer ccx uses, and does not stop at a damaged
  `version.json`: it leaves the file as it is and says what to do, as `ccx doctor` does (#1895).
