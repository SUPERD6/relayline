- When a delegated step ends, ccx now waits up to one second for a checkpoint heartbeat already in progress.
  Interrupting a step still returns if the write stalls (#1497).
