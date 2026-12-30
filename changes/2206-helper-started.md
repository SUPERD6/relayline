- Wait for the separate helper to report its own PID before checking which processes are still running in the
  nested ccx test on macOS and Linux. Keep a single process snapshot and the exact PID assertion.
