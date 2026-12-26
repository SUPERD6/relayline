- `ccx sync` no longer copies an MCP server from Codex, or registers one from the hub with a tool, when its command seems to
  hold a key or a password. It says the name only and leaves the rest to you. The same goes for a connection to ccx itself,
  which is made for one tool under its own name and rights. **An earlier `ccx sync` may have copied such an entry**: the next
  `ccx sync --only mcp` names it, so you can take it out of the hub registry and the other tool (with a
  sync script of your own, `external_sync`, look into the registry yourself).
- An entry of the hub registry without a command (a URL server) no longer stops `ccx sync`.
