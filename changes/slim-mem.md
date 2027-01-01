- Internal: every `ccx mem` command is a function of its own, and the session start says its parts one method after another (it was one
  function of 372 lines); behaviour unchanged. When an unexpected error stops a start, the hook log names the part it happened in
  more closely (`old_notes` instead of `cmd_mem`).
