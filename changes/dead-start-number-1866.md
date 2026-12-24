- `run` and `show` of the MCP server: a job whose process ended before it wrote its record no longer counts as running
  when another process has taken its number since (seen on Windows): its start is kept next to the number (#1866)
