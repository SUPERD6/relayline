- MCP job tools: one `ccx_show` can wait 10 minutes instead of 50 seconds where the client is known to allow it, so the AI that
  handed out a job asks far less often. `ccx-handoff config` writes `--wait-limit 600` for the members `claude`, `codex` and `antigravity`
  (with `tool_timeout_sec` or `timeoutSeconds` in the entry) and 50 for any other name. A wait still ends at once when the job is over, broke
  off (now within about 2 seconds, not up to 20) or needs the person. After a client gave up on a long wait, the connection goes back to 50 seconds; the job is not
  touched. Entries printed before keep their 50: print them again to change it. Not tried with the real programs yet.
- Each call of the job tools adds one line of numbers to `state/mcp-calls.jsonl` (who, tool, job id, seconds, characters), so that the cost of following a job can be measured.
- The id of a job that was held for settings in the repository names the new one (`same_as`) once the same request was sent again.
- Errors of `ccx_run` say in `started` whether a job may be running (`no` or `unknown`), so that work is not sent twice. Fixes #1785, #1786, #1787.
