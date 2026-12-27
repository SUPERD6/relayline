- Tests only: the stand-in for a tool that works on after its starter ended is a copy of bash (a copy of `sleep` ends at once
  on Ubuntu 26.04, #2158; without the flags of the file, which macOS refuses), and the test of the list that goes on by itself waits until each `ccx q run` has ended (#2157).
