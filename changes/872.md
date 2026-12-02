- `ccx undo <run> --apply` now refuses before touching anything when a tracked path it would put back is a folder now
  (before, `git checkout` deleted the folder and its untracked files, then moving them aside raised and nothing was
  recorded): no checkout, no copy, no move, no `undone.json`, no undo event or verdict; the answer has `applied: false`
  and a `refused` text naming the paths and saying to move the folder away and run it again; exit code 2. The preview is
  unchanged except one sentence of its warning (#870). Nothing was removed.
