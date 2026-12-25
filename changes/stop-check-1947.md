- The test that a stop leaves nothing running no longer takes a process that the system is just clearing away for a
  running one; when it does fail, it says which process is left, with its state, parent and process group. ccx itself
  is unchanged (#1947).
