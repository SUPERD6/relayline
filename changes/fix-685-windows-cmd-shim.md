- Windows: `ccx fresh --launch` and the MCP registration in `ccx sync` (`claude mcp get/add-json`, `codex mcp add`) no
  longer hand their text arguments (prompt, JSON config, env values) to a `.cmd` shim, where cmd.exe would re-interpret
  `&`, `|`, `%`, `^` and quotes; they go through `direct_argv` like `codex queue`. With only a shim and no native
  entry, `fresh --launch` prints `launch: not started` (exit 2) and `sync` reports a one-line error, and no child is
  started (#685).
