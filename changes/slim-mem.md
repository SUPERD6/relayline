- Internal: every `ccx mem` command is a function of its own, and the session start says its parts one method after another (it was one
  function of 372 lines); behaviour unchanged, apart from the function named in two logs: an unexpected error names the part it
  happened in (`_slim_start`, `_full_start` or `old_notes` instead of `cmd_mem`), and a start stopped by its time limit while
  saving names the one that saved (`save`, `_full_start` or `_slim_start`; the parts it left out are in `left_out`, as before).
