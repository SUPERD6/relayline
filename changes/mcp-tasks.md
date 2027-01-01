- MCP: `--tasks` on the entry of a client lets its own program wait for a long job, the official way (the MCP tasks
  extension). `ccx_show` with a long `wait` is then answered at once with a task, and the AI gets one answer at the end,
  also past the client's time limit for a call. Off unless added; a client that cannot follow a task is answered as before,
  and to stop waiting does not stop the job (`docs/mcp-jobs.md`). Experimental: run with the real Claude Code 2.1.358 and
  Codex 0.180.0 against a made-up model only, on Linux.
