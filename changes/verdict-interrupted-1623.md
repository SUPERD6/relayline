- `ccx q done --grant` writes the runs' verdicts before the queue, as `q done` without a grant already did. Cut off in
  between, the queue has no verdict yet and giving it again completes it; before, it could say accepted over a run
  nobody had judged, with the one-time grant already used. A busy verdict now names its run and keeps the grant (#1623).
- Workbench: accepting or returning a queue piece writes the same fields as `ccx q done`, so accepting a piece that was
  `unverified` and taking it back later with `ccx verify RUN --ok 0` reads "returned" instead of contradicting records.
  A finished piece with no merge on record now says so and shows the `ccx q accept` command (#1623).
