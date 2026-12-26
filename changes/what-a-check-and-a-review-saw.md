### Fixed
- An independent review is given what changed in the whole repository, not only below the folder of the task. New files outside that folder which the run
  did not name are listed for the reviewer by name only, and the receipt says so.
- A check that ran no test at all, or whose options cannot be read, is no proof: the receipt says that no test ran, and the work
  counts as not checked.
- A test file that was given a name or a place by which it may not run any more counts as an edited test.
- `ccx` merging by itself (autonomy L2) looks at the run's record once more right before the merge, and a verdict given meanwhile
  holds: rejected, put aside, checked again or stopped work is not merged.
- A relay packet no longer lists work that failed, was blocked or did not pass its check among what is done, and names what it left open.
- The one interface: who takes no part, who reviews and what checks it hold for the whole job, not only for its first round.
