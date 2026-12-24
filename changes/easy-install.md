- New: `ccx mcp add` (experimental) connects the project of the current folder to the Claude Code, Codex and Antigravity
  installed here over MCP, through each tool's own command, then starts each connection to see whether it works.
  `ccx mcp status` looks again, `ccx mcp remove` takes them out, and `ccx uninstall` does so for every project. Without
  `--apply` nothing is changed; without `--jobs` the AI can only look at jobs and leave notes. Tried on Linux with the
  three real programs, not logged in; not on Windows or macOS.
- `ccx sync` no longer copies the MCP entry that connects Codex to ccx over to Claude Code: it names the tool it is for.
- `ccx demo` first runs one small job in the terminal: two pretend AIs and the real ccx, one runs out of quota half way,
  the other finishes. `--page-only` leaves it out.
- The practice server knows `practice: half`: the first AI writes one file of two and has no quota left, the second writes
  the other.
- The README opens with what happens when a quota runs out, how far that is tested, and when not to use ccx. The install
  page starts with one path, step by step: what to type, what you should see, and what to do if you don't.
