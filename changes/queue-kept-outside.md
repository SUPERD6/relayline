- The work queue now goes by ccx's own copy of what it wrote, kept outside the project (`<hub>/ccx/queues/`), and no
  longer by the file in the project folder alone, which anything that works in the project can write to. Pieces,
  verdicts and the spending limit come from that copy. `.ccx/queue/queue.jsonl` stays where it was and complete, so an
  older ccx still works with it; a line missing there is put back with the next write.
- New `ccx q confirm`: something in the project's queue file that ccx did not write (it came with a clone, from an older
  ccx, or from a program at work there) does nothing by itself. `ccx q ls`, `ccx q tree` and the end of `ccx q run` say
  that it is there; `ccx q confirm` shows it and gives the command to take over exactly what it showed, or to set it
  aside in ccx's folder (`--ok 0`). It is a command of its own because none of the others fits: `q done` judges work
  that was done, `q add` would give the piece another number, and `verify` is about a run. A job started by ccx cannot
  use it.
- Queues that are there already go on as they are: the first time this version writes to a queue or starts an agent, it
  takes over the queue of every project it knows, once. A project ccx never worked in asks for one `ccx q confirm`, and so
  can a queue in a subfolder of a repository whose pieces all ran in worktrees. A
  project folder that is moved, renamed or swapped with another one keeps its own queue. When ccx cannot be sure that it
  is the same folder (made anew under the old name, moved to another disk), or its queue file lost something on the way,
  nothing goes on there until `ccx q confirm` was answered.
  Let a `ccx q run` of the older version finish before you update: what it writes afterwards waits for `ccx q confirm`.
- Two ccx processes can no longer write to one queue at the same time when the lock file in the project is removed: a lock
  in ccx's own folder is held as well. When `.ccx` or `.ccx/queue` is a link to another folder, ccx writes no queue there
  and says so, before anything else is written.
- `ccx verify` reaches the piece also when the project's queue file is gone.
- **A change:** deleting `.ccx/queue/queue.jsonl` no longer empties the queue. It goes on as ccx has it, and the next
  write puts the file back. For a new, empty queue: `ccx q confirm deleted` (the old content is kept in ccx's folder).
- `ccx now`, both web pages and the hints at session start list a queue that waits for `ccx q confirm`, with the line to
  type. A queue that ccx has no copy of, in a project that is not in its list (`ccx projects`), is told only in that project.
- A line of the queue file that was cut off while it was written, or has a byte that is not UTF-8, is skipped and counted
  as a damaged line; it no longer makes the whole queue unreadable.
- `ccx q confirm` does not take over an entry that would stop the queue's own commands (a field of the wrong kind, a
  piece that waits for one that is not there, a circle), and says what it is.
- From a sandbox in which ccx cannot write its own folder, `ccx q add` still works; the piece waits for `ccx q confirm`.
  A check given with it (`--check`) then runs only when the rules for checks from a plan allow it.
