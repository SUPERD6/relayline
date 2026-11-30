- `ccx sync` / `ccx setup` no longer write config for a tool that is not installed: the Claude `settings.json` hooks,
  the Codex `config.toml` hook block and the official tools' memory blocks are skipped (the plan says
  "(skip) ... not installed") when `claude` / `codex` is neither on PATH nor named by `CCX_<AGENT>_BIN`. Installed
  tools get the same content as before, and `ccx uninstall` still removes ccx's blocks from either tool (#691).
