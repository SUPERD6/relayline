- `ccx ui` no longer calls a partial undo "Undone" (#892): the run card says "Partly undone" and names the files
  `undone.json` records as left (`not_undone`) or not moved aside (`not_moved`), with the total when there are many;
  an unreadable or invalid record is said to be one, and no undo button is offered for it. Not covered, because
  `undone.json` does not record it: files not put back after a failed copy, and a run's new file `git add`ed later.
