- Fixed: the JSON files ccx keeps (run records, undo snapshots, the project catalog, levels, claims, notices, caches and more, 46
  places) are all written the same way, in one step. Before, some were written in place, so a process killed at that moment
  could leave half a file, and some used a fixed temporary name that two processes at once could take from each other.
- Fixed: with a project catalog that could not be read, ccx went on as if there were none, and a project set to L0 (propose
  only) was treated like any other folder. Every project counts as L0 now until `ccx projects scan` has made the catalog again.
  A scan also names the projects a level is set for that it did not find (a renamed one needs its level set again).
- Fixed: the record of a `ccx q accept` that was cut off after its merge was dropped when it could not be read. It stays, and the
  next accept into that branch stops and says what to look at.
- Added: `ccx doctor` names the state files that cannot be read (row `state files`), and a session start removes what a killed
  write left in ccx's folder and in the newest 200 runs, once it is an hour old.
