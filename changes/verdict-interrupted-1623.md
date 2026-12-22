- `ccx q done --grant` writes the runs' verdicts before the queue, as `q done` without a grant already did. Cut off in between, the queue still asks for the verdict; before, it could say accepted over a run nobody had
  judged, with the one-time grant already used (#1623).
- Workbench: accepting or returning a queue piece writes the same fields as `ccx q done`, so an accept taken back later
  with `ccx verify RUN --ok 0` reads "returned" instead of contradicting records. A finished piece whose branch is not
  merged now says so and names `ccx q accept` (#1623).
