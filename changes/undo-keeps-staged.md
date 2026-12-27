- `ccx undo`: a version of a file that you had only staged stays when a later round of the same work stages the file again. Undo
  puts it back into the index without what the work did in it. Where the two are in the same lines, nothing is undone and nothing
  is touched, and the answer names the file and how to see that version. So it is with a staged empty file and with a file of
  which only its mode was staged. A staged version that is not put back (a run on its own staged over it) is named with the
  command that shows it, on both pages too. After a run that was cut off nobody can be sure whose such a version is: undo says so.
- Taking in what a job made in its copy, and bringing back what an undo took out: ccx now keeps what it needs to tell whether
  those files are still the same, however long they are. Where it cannot tell, it leaves everything as it is and names the files
  and the folder they are in.
- `ccx q accept` names in `changed_after` the files in the worktree that are not as the last run there left them, or says that it
  cannot tell. They come in as before. On both pages such a piece is not taken in: the answer has the command for the terminal.
