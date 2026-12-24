- The conflict check before and after every run reads the index: one `git ls-files -u` instead of `git status` and two
  `git diff`, so it compares no file and starts fewer programs. It reports the same conflicts. One that was staged since the
  dispatch still takes a `git diff` in a write run; a read run no longer lists it as waiting (#765, #766).
