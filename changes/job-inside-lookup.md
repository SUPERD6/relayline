- `ccx_run` over MCP recognises more reliably whether the AI that asks is itself doing a ccx job. When that stays open for a
  job that may still be at work, no job starts and the answer names it; once it is over, or was ended with `ccx stop ID`,
  jobs can start again. An AI that was open before the job, or that something older surely started, is not held back
  (two rare exceptions on Windows and macOS: docs/mcp-jobs.md).
