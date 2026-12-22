- A damaged `routing-state.json` (what routing learned), `cursors.json` (shared memory) or `context-hints.json` is no
  longer treated as empty and wiped by the next write (#1547): it is kept as `<name>.bad-<time>`, one line on stderr says
  so, and a new file is started. One that cannot be read is left alone. These files are now replaced whole, so a writer
  killed midway leaves the old one. `context-hints.json` keeps the latest 100 conversations and has a lock; when it is
  busy, the hint is shown and not counted. `ccx doctor --backfill-kinds` says so when it meets a damaged file instead of
  "no learned history yet". `ccx project init` also ignores `.ccx/cursors.json.*`.
