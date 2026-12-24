- A run's record says which ccx ran it (`ccx`), in what format it is (`fmt`) and, for each attempt, which version of the
  tool did the work (`cli_version`); the ledger row has them too. A record in a newer format than this ccx knows is shown,
  never written, and says to upgrade; `ccx init` no longer puts a newer hub's format number back.
- `ccx stats` no longer stops at a ledger row that lacks a field: the row counts under `unknown`.
