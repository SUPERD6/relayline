- The page and `ccx api` undo what `ccx undo` undoes: a file that git did not track before the run, which later work changed in other lines, no longer
  makes them say that the run did not change it.
- Undo sees that somebody changed only the line ends of a new file that a run made (git calls the two the same where it converts line ends). It then
  touches nothing and names the file, and a follow-up run no longer counts that change as the AI's. Runs that an older ccx recorded are judged as before.
- When git ignores some of a run's files by now, the page can undo the rest: its confirm step no longer says that something has changed.
- When the note of an earlier accept cannot be read, the page and `ccx api` neither undo nor accept that job and name the note. Before, only the
  later rounds went, and the page said that all of it was undone.
