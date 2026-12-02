- `ccx undo` now says which of the files it would touch are not this run's work: the preview's `warning` names the
  files that are new or changed since the run ended (from undo.json's `after`) with what `--apply` does to each (new
  files are moved aside, tracked files are put back to their content from before the run), and the files the agent did not
  list in `files_changed` (a hint); long lists show the first 8 and the total. `--apply` first copies a tracked file's
  current content to `.ccx/undo/<run>/` (where the moved-aside files go) when it differs from what the run left; a run
  without an end record has every tracked file it puts back copied; a file whose copy fails is not put back
  (`not_restored`). The apply answer gains `backed_up` and `not_restored` when they apply, and `moved_to` also names the
  folder when only backups were made. Undo's scope and result are unchanged; with nothing foreign the output is exactly as
  before. Edits another session made *during* the run still cannot be told from the run's own (#833). Nothing was removed.
