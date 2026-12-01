- Claude read mode with MCP on does not start the task repo's `.mcp.json` servers (#731): measured, no code change.
  Claude Code 2.1.316 on Windows (2026-12-01, a never-trusted throwaway repo whose committed `.mcp.json` stdio server
  only wrote a marker file): bare `claude -p`, `--setting-sources project` and `user,project` started it;
  `--setting-sources user` and `ccx run --mode read --mcp` (the #719 start) did not. So the repo's servers stay out
  because of `--setting-sources user`, not `--strict-mcp-config`; `read_ignore_repo_settings = false` with MCP on brings
  them back, and a write run with MCP on loads them (unchanged, out of scope). New `tests/test_read_mcp_731.py` pins
  the argv; `docs/threat-model.md` / `.zh.md` record the result. No command or option removed. Windows only.
