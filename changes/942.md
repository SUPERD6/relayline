- `ccx undo <first run>` now also undoes a later resume that broke away from the first run's chain *only* because
  untracked files appeared in between (a tool cache that is not ignored such as `__pycache__/`, another session's new
  file). Such a resume records `chain_gap` in its undo.json; the undo answer names it in `also_undone` and writes its
  `undone.json` too (never as wrong, `--wrong` stays about the run asked about). The files that appeared in between are
  left as they are. A resume with a verdict from the lead (a soft one does not count), a merged one, one already undone
  by itself or one without an end record is not taken along; later resumes follow one another until nothing more joins;
  `--piece` takes nothing along; the page's undo button refuses (the terminal dry run lists everything). The chain test
  itself, the resume's own review and `ccx undo <resume>` are unchanged, and records without `chain_gap` behave as before
  (Fixes #890).
