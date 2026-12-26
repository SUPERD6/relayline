- `ccx undo` takes back all of a run or nothing. It used to take back a part when something had been changed since: the other files
  went, the changed ones stayed with the run's work in them, and a file the run had made was moved away with what you had written in it.
  Now, when what a run changed or made was changed again since, or one file cannot be put back safely, `--apply` touches nothing, names the
  files and the reason (`changed_since`, `refused`), records nothing as undone and ends with exit code 2. A grant and the page answer the same.
- It puts back files that git does not track, which a run changed or deleted, from the copy made at the start. It used to say
  "nothing to undo" of a run that had spoiled only such files, and the page called the folder as it was before.
- A resume after you wrote in a file that the run before it had made is a work of its own now, as it already was after an edit in a tracked file.
- The page no longer refuses an undo because other files, which the run did not change, changed since.
- A job that was accepted, changed again and accepted once more: the page says that both together cannot be taken out yet. It said that the
  job had no changes.
- When it cannot go on half-way (a file is in use, the disk is full, git stops, you press Ctrl+C), it puts back what it had already
  done and says that every file is as it was; if even that fails, it names those files and where the copies are.
- `ccx undo --apply` that did its work but had to leave a file (no copy of it, git told not to look at it, ignored at the start) ends with
  exit code 2 too. The page calls that done, and names what stayed.
- The page no longer ends an undo that takes longer than 90 seconds. It and `ccx undo RUN` say beforehand when `--apply` would be refused, for every reason.
- When a file without a copy stayed, that is on the record too (`undone.json`), so that nobody is told later that all of it went. The page names it, and such an
  undo can be taken back like any other.
- A new file that the run gave to git (`git add`, `git mv`) goes too when it was taken out of the index since, by you or by bringing an undo back. It
  used to stay, and undo said that it was done.
- A new file of the run that git ignores by now stays and is named (exit code 2): nobody can tell for sure whether it was there before, or who wrote it
  last.
- A git repository inside the project is never moved, also when the run made it: git does not say what is in it, and that may be yours. It stays
  and is named (exit code 2, unless it surely came after the run). It used to be moved away, with what you had in that folder or wrote there since.
- Line ends that a run changed go back also when the file was only saved again since.
