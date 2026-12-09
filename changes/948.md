- `ccx undo`: a damaged `undone.json` (`undone_with` a list, dict or number) or a `chain_gap.added` whose items are not
  all names no longer makes the command fail; such a record is read as "says nothing" and the run is left as it is.
  The `undone.json` of a run undone together with the first run now carries `lists_scope: "group"` when it copies the
  group's `not_undone` / `not_moved` lists; a failing `chain_gap` check leaves `chain_gap_error` (error kind and a short
  message) in the resume's undo.json. README notes the known limit that a same-name file made by a later resume is moved
  to `.ccx/undo/` by a repeated undo (moved, never deleted). No command or option changed (Refs #890, Fixes #943).
