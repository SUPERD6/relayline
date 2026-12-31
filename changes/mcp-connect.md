- New: `ccx mcp add` (experimental) connects the project of the current folder to the Claude Code, Codex and Antigravity
  installed here over MCP, through each tool's own command, then starts each connection to see whether it works.
  `ccx mcp status` looks again, `ccx mcp remove` takes them out, and `ccx uninstall` does so for every project (it ends with
  1 when a tool does not let go of one). Without
  `--apply` nothing is changed; without `--jobs` the AI can only look at jobs and leave notes. `ccx mcp config cursor`
  (or `vscode`, `opencode`, a name of your own ...) prints the entry another program needs, for you to paste.
- `ccx sync` says nothing about an MCP entry `ccx mcp add` made for Codex, and still copies it nowhere.
- The guide says how to connect each program, where the entry goes, and which were tried.
