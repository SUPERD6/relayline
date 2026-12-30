- Tests now keep track of both interrupted runs so their simulated agents stop before the temporary directory
  is removed. This avoids a race with a late session write during cleanup (#2266).
