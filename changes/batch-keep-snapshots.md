- `ccx undo` keeps working on old runs: the copy it goes by is now a small pack in the project's git folder that git's
  own clean-up leaves alone (#1872). The copy holds the whole folder; new files that look like they hold a key, or are
  over 20 MB, are only named, and the receipt says under `copies` which of them the run changed. A file git did not track
  is not put back by the undo; the receipt gives the command that fetches its earlier text from the copy.
- `ccx undo` no longer takes a folder in the middle of a merge for one without changes.
- New setting `snapshots.end` (off, experimental): also keep a copy of how a write run left the files, the list of what
  changed and which commits came in meanwhile.
- New `events.jsonl` in each write run's folder: one line per thing that happened, only ever added to. The copies are the
  first to be written there; `ccx doctor` has a row for damaged ones.
- The commits ccx makes of a piece's work are titled with the run's number and the files, no longer with the label the
  lead gave the work.
