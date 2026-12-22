- `ccx undo` on Windows: a tracked file that had edits not yet staged when the run started, and that the run deleted,
  comes back with those edits. Before, undo took the entry in the git index for the run's own staged work, left the
  file missing and still recorded the run as undone (since #1487). The index entry stays as it was.
