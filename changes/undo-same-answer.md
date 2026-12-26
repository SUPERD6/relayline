- The page and `ccx api` undo what `ccx undo` undoes: a file that git did not track before the run, which later work changed in other lines, no longer
  makes them say that the run did not change it.
- Undo sees that somebody changed only the line ends of a new file that a run made (git calls the two the same where it converts line ends). It then
  touches nothing and names the file, and a follow-up run no longer counts that change as the AI's. Not seen: in a file that git tracks by now, in a
  run that an older ccx recorded, and when one of the new files could not be read as the run ended. `git stash -u` and `git stash pop` may write such
  a file with other line ends too; then undo stops as well.
- When git ignores some of a run's files by now, the pages can undo the rest: their confirm step no longer says that something has changed, and it names what stays.
- When the note of an earlier accept is damaged, or gone while a later one tells of it, the page and `ccx api` neither undo, accept nor bring back that
  job; the job's page says why, which file it is and what to do. Before, only the later rounds went, and the page said that all of it was undone. That
  the note is gone can only be told for what is accepted from now on. `ccx q accept` and `ccx who` no longer call a damaged note a move that was cut off.
  An undo is also refused when it is the record of that earlier run that cannot be read. The page shows such notes while a job waits for an answer too.
