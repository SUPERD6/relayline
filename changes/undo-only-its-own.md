- `ccx undo RUN --piece ID` of a piece that declared a folder no longer takes back a file in it that another piece declared: the closest path that was declared
  has the file. The results of `ccx batch --merge` list each piece's files the same way.
- `ccx batch --merge`: the check of a piece that was done again in a run of its own is run once more when another piece's own run came after it. When it
  fails then, the piece is `check_failed` and not reported as done.
- `ccx undo` no longer moves a file aside that was there before the run and that git ignored, when the run changed the rule in a `.gitignore` that git does
  not track or that is ignored itself, or in `.git/info/exclude`: the rules of the start count. Without a copy of them the files stay and are named.
- `ccx q accept` merges each piece as it ended, by its own commit; `not_with_it` names a later run in the same worktree that stays out until its own piece is
  accepted, and `ccx undo` of the piece takes just that out again. When ccx cannot tell the two apart, nothing is merged until you said that the later run
  is right.
- An accept that was cut off before its check, whose merge somebody then took out only in part, still stops the next accept and `ccx autonomy merge`: it names
  the files that are left and the ways on. The note of it goes once all of the merge is out.
