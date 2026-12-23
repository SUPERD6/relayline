- MCP job tools: one `ccx_show` can wait 10 minutes instead of 50 seconds where the client is known to allow it, so the
  AI that handed out a job asks far less often. `ccx-handoff config` writes `--wait-limit 600` for the members `claude`,
  `codex` and `antigravity` (with `tool_timeout_sec` or `timeoutSeconds` in the entry) and 50 for any other name. A wait
  still ends at once when the job is over or comes to need the person; one that asks for a job by its id now notices
  within about 2 seconds, not up to 20, that the job broke off. After a client cancelled a long wait it gets short ones
  for ten minutes; the job is not touched. Entries printed before keep their 50: print them again to change it. Not
  tried with the real programs yet. Fixes #1787.
- Each call of the job tools adds one line to `<hub>/ccx/mcp-calls.jsonl` (time, who, tool, job id, seconds, characters;
  no text), so that the cost of following a job can be measured.
- The id of a job that was held for settings in the repository names the job that has the request now (`same_as`).
  Fixes #1785.
- Errors of `ccx_run` say in `started` whether a job of the request may be running (`no` or `unknown`), so that work is
  not sent twice. Fixes #1786.
- `ccx-handoff practice`: a pretend AI also starts where ccx is reached through a linked folder.
- A review that passed but is not independent (done by the company that did the work, after a quota hand-over often the
  only one left; or it is not known who else wrote the files) no longer reads just `review=pass`: the last line of `ccx
  run` and `review` in `ccx_show` say `pass (not independent: counts as not reviewed)`. Only the
  words change; `ok`, exit codes, the record and what is merged stay. Refs #1796.
