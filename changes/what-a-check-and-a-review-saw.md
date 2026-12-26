- An independent review is given what changed in the whole repository, not only below the folder of the task; the
  folder of the task comes first. New files outside that folder which the run did not name may be another session's:
  they are listed for the reviewer by name only, and the receipt says so. When the run did not say what it changed,
  such a pass counts as in doubt; the same when an earlier round of the work did not say.
- A check that ran no test at all is no proof: the receipt says that no test ran, the queue leaves the piece to you,
  and nothing is learned from it. Tests that an option or the settings of pytest leave out are not listed as run; when a `conftest.py` has a list of what to leave out,
  the receipt says that some may not have run.
- A test file that was given a name or a place by which it may not run any more counts as an edited test.
- `ccx` merging by itself (autonomy L2) looks at the run's record once more right before the merge, and a verdict given
  meanwhile holds: rejected, put aside, checked again or stopped work is not merged.
- A relay packet no longer lists work that failed, was blocked or did not pass its check among what is done, and names
  what it left open.
- The one interface: who takes no part, who reviews and what checks it hold for the whole job, not only for its first
  round. An AI that was left out takes part again once you name it. Where somebody is left out, the reviewer is fixed
  when the work starts, so small changes are reviewed too.
