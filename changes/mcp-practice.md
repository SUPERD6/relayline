- **Try a program against the MCP job tools without cost**: `python -I -S -B ccx/mcp_handoff.py practice --folder DIR
  --actor NAME` serves the same four tools with two pretend AIs, in a folder of its own. Words in the task choose what
  happens (`practice: partial`, `practice: issues`, ...); see docs/mcp-jobs.md.
- A job whose correction the reviewer turned down again is `review found problems` in the MCP job tools, no longer `failed`.
- The MCP job tools refuse an AI that is not installed at once (`ccx_run` with `to`; before, the job looked `running`, #1658),
  and say why a job ended before it began instead of the last line of its log.
- The answer of the MCP job tools no longer advises `--force`, which they do not offer (#1662).
- `CCX_<AGENT>_BIN=none` makes ccx treat that AI tool as not installed.
- The same task sent again to the MCP job tools while it is being done (under another `request_id`, by another AI, or started
  by hand) gives the id of the job that is doing it, instead of a second job or "not started".
