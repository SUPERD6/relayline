### Fixed
- `ccx run --carry-on` took a conversation for finished that had ended its turn with words ("waiting for the tests, then b.py") while a
  command in the background, a sub-agent or a timer it had started still ran (#1842). Claude Code and Antigravity, if still
  open, wake by themselves when that ends and go on, so two would have changed the same files. It now asks for `--old-stopped`
  while anything the conversation started was not seen to end; for Codex, which does not wake, because its command may still change files.
- The notice at the start of a session says "ask first" about such a turn of Claude Code or Antigravity when it is the last one, instead of
  nothing, and also when that turn stopped on a limit or an error, instead of "it stopped".
