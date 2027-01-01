- Fixed: work whose check reports a failed test, though its command ended with exit code 0 (`pytest -q | tail -5`, `... || true`),
  was still called `DONE` when another company's review had passed it, and a queue went on with what builds on it. A
  review no longer makes up for that: the run is `UNVERIFIED` and says why, its piece is `unverified`, and what waits for it
  starts once somebody looked (`ccx verify <run> --ok 1`, or `ccx q accept <id>` for a piece on a branch). The same holds for
  tasks done together (`ccx batch --merge`), a review that comes later, MCP (`not verified`) and the pages. Other `unconfirmed` checks are as before: a review that passed
  the whole change is enough. See docs/check-counts.md.
