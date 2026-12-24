- New setting `snapshots.no_git` (off, experimental): in a folder that is not in git, ccx copies the folder before a write run,
  so that `ccx undo` works there too. The copies are in ccx's hub, nothing is put into the folder. When the copy cannot be
  made (disk full, no git, folder too large) the run does not start and the message says why; `ccx run --no-copy` and
  `ccx resume --no-copy` start it without one, which is yours to say: an AI that ccx started is refused.
- A `--bg` run refused before it started for want of disk space now leaves a finished record, so `ccx show --wait` ends at once.
- `ccx undo` and the page's Undo name the files that are not as they were before the run and that no copy was kept of
  (key files, files over 20 MB): they are not put back. In git projects too.
