- Internal: each of these records is now written in one place: a run's `merge.json` (`autonomy.keep_merge`, was in two), a
  run's `undo.json` (`workspace.keep_snapshot`, was in four) and the page's `ui-actions.jsonl` (`ccx/uiactions.py`, was in
  three). Their fields are the same; in `ui-actions.jsonl` every line now writes non-ASCII text as `\uXXXX`, as the lines
  for commands already did (#1589).
