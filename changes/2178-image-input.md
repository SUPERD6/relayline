- `ccx run --to codex` and `ccx resume` accept repeatable `--image FILE` for local PNGs in the working folder.
  Experimental, tested with fake CLIs. Same-session retries check the files again. Unsupported routes, reviews,
  handoffs and plans stop with an explanation instead of dropping or forwarding attachments. Image runs keep
  filtered event logs and require manual file selection after a stop or a request for write access.
  These limits apply even to earlier run IDs in the same session. Image follow-ups override earlier requests
  for parallel work. Image writes skip configured page walks and explain why in the receipt.
  The receipt distinguishes a request from an explicit rejection, including a warning that Codex is proceeding
  without images. Such runs fail. First-try statistics exclude the input refusal as a reason to blame the agent.
  Logs filter common decimal and hexadecimal PNG byte dumps, including
  unpadded Python `hex()` output split across reply fields. For a transcript missing its
  session ID, a handoff checks the rollout filename and stops if it cannot rule out an image session (#2178).
