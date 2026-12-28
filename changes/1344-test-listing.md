- The evaluation cleanup test waits for its own child and command line to become visible in the process list.
  It checks that the child really exits and that the cleanup was logged (#1344).
