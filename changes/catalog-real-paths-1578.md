- **A project scanned through a link is treated like one scanned by its real folder** (#1578). The catalog holds
  a path as `ccx projects scan` was given it. With a symlink or junction in it, a plain `ccx run --cwd` and
  `ccx autonomy merge` did not find the project by its real folder, so its L0 was not applied and nothing said so. The
  catalog now also compares the real folders, by the one rule the MCP job tools had. `ccx projects scan --root .` writes
  full paths, so that it is found too (if you
  did that before: run it again in that folder, with `--root .`, then look at the levels).
