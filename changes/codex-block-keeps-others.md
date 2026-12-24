- `ccx sync --apply` and `ccx uninstall` no longer delete what Codex itself wrote inside ccx's block of `config.toml`, such
  as an MCP server from `codex mcp add`: it is kept and moved below the block (#1907).
