- Tests only: the stand-in for a tool that works on after its starter ended is a copy of bash, of its bytes and not of the
  file's flags, which macOS lets nobody set. A copy of `sleep` ends at once on Ubuntu 26.04 (#2158). The test of the list that
  goes on by itself waits until each `ccx q run` has ended (#2157).
