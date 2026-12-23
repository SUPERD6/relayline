- `ccx show <id>` (`doing`, also with `--full` and when `--wait N` runs out) and `ccx now` say what the AI of a
  running job was last seen to do, such as `running pytest -q`; secrets are masked, and nothing is stored (#1835). While
  ccx checks or has the work reviewed, there is no such line. A Codex command that goes on after its call was answered
  counts as running until its log says it ended. Tried with fake CLIs only.
  `ccx_show` over MCP now tells a command that still runs (`running`) from one that ended (`ran`).
