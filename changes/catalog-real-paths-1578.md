- **A project scanned through a link keeps its level and its approval rules in every command** (#1578). The catalog holds
  a path as `ccx projects scan` was given it. With a symlink or junction in it, a plain `ccx run --cwd` and
  `ccx autonomy merge` did not find the project by its real folder, so its L0 was not applied and nothing said so. The
  catalog now also compares the real folders, by the one rule the MCP job tools had.
