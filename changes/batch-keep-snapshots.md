- `ccx undo` keeps working on old runs: the copy it goes by is now a small pack in the project's git folder that git's
  own clean-up leaves alone (#1872). The copy holds the whole folder; new files that look like they hold a key, or are
  over 20 MB, are only named, and the receipt says under `copies` which of them the run changed.
- `ccx undo` no longer takes a folder in the middle of a merge for one without changes.
- New setting `snapshots.end` (off, experimental): also keep a copy of how a write run left the files, the list of what
  changed and which commits came in meanwhile.
