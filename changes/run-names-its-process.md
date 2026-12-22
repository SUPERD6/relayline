- A run's record says from its first write on which ccx process started it (`started_by`). Before, that came only with the
  number of its sub-agent; when Windows refused that one write for over 3 seconds, the record named neither until its next
  write, and the MCP job tools did not recognise the job as running above them. Only those tools go by the new field: the
  sweep, `ccx stop` and `ccx resume` decide as before.
