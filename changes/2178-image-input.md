- `ccx run --to codex` and `ccx resume` accept repeatable `--image FILE` for local PNGs in the working folder.
  Experimental, tested with fake CLIs. Same-session retries check the files again. Unsupported routes, reviews,
  handoffs and plans stop with an explanation instead of dropping or forwarding attachments (#2178).
