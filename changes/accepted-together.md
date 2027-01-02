- Fixed: `ccx q accept` of several pieces (`--all-ready` too) said all was well, exit code 0, when a later piece broke an earlier
  one and its own check did not notice. Each check that ran before the last piece landed now runs once more on the final code,
  the same command only once. `broken_together` (exit code 2) names the pieces that do not go together and how to take the later
  one out; nothing is taken back by itself.
