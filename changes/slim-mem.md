- Internal: every `ccx mem` command is a function of its own, and the session start says its parts one method after another (it was one
  function of 372 lines); behaviour unchanged, apart from the function named in two logs: an unexpected
  error, and a start stopped by its time limit, now name the part they happened in instead of `cmd_mem`.
