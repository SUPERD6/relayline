- Internal: in the work layer, the group of files that all import one another shrinks from 27 to 5; behaviour unchanged.
  Moved: what a run changed and its test files (`ccx/changed.py`, from `review`), which files git does not track changed since the start (`ccx/untracked.py`, from
  `workspace`), the one-merge-at-a-time lock
  (`ccx/landing.py`, from `autonomy`), the L2 merge itself (`ccx/automerge.py`, from `autonomy`), "are its changes still
  there" (`ccx/stillthere.py`, from `accept`), a merged run's pieces (`ccx/pieces.py`, from `merge`), reading git's
  file names (`gitpaths`, from `workspace`), whether a run whose record cannot be read may be at work (`recover`, from
  `workspace`), the lead's own endpoint (`childenv`, from `delegate` and `quota`), and a few
  single functions to the one module that needs them lower down. `autonomy.merge` is now `automerge.merge`,
  `sessionguard.start` is `archive.start_resumed` (#1589).
