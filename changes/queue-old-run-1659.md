- A queue piece that failed and is started afresh no longer keeps the id of its failed run while the new one works. When
  the new run's result could not be written back, `ccx q done <id> --ok 1` put the verdict on the failed run, and routing
  learned from it. A start that came to nothing gives the piece its earlier run back, and `ccx q resume` starts such a
  piece afresh when its new run left no session, not in the failed run's old one (#1659).
