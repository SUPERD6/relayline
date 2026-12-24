- `ccx show <id>` (`doing`, also with `--full` and when `--wait N` runs out) and `ccx now` say which command the AI of a
  running job still runs, else what it was last seen to do, such as `running pytest -q`; secrets are masked, and nothing
  is stored (#1835). While ccx checks or has the work reviewed, there is no such line. It is read from what the AI's
  program prints, where Codex names each command's begin and end, also of one started from a script. Tried with fake
  CLIs, and with the real Codex 0.180.0 on Linux with a made-up model.
  `ccx_show` over MCP now tells a command that still runs (`running`) from one that ended (`ran`).
