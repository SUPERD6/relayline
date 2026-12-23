- `ccx run --carry-on`: ccx no longer runs `git status` and `git diff` in the folder for the page about the old
  conversation; the AI that goes on is told to look itself. Test files and test settings that conversation had changed are
  named in the result (`edited_tests_before`, never shown as `DONE`) and to the reviewer: the check's marks, the review
  and the undo count only from the moment it took over.
