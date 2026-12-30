- `ccx q run` and `ccx q resume` recheck the current default spending cap before starting each piece or recording
  a shared cap for split work. A command admitted as a reduction cannot raise a cap lowered while the queue runs.
  A split part cannot fall back to a higher cap when the list cap could not be saved. Charges recorded during
  routing count toward the piece's limits. If the settings lock is unavailable, the queue waits for a later run
  without consuming a retry.
