- `ccx stop <run_id>` and `ccx stop <run_id> --abandon` cancel a launch during preparation, including the wait for
  the project's remote. If the child process exists but its PID is still missing from the run record, ccx ends it
  without sending the task. If the PID could not be written down (the record was busy or the disk full), the agent may
  have begun and is ended as well. Once the PID is recorded, `--abandon` leaves the agent running as before. A plain stop
  still blocks a task waiting to be sent (#2160).
