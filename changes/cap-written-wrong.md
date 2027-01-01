- Fixed: a spending cap in the settings that is no plain number (`[run] max_usd = "$5"`, `"5 USD"`, `[]`) was read as "no
  limit", and nothing said so. It now stops a job before any agent starts, like a negative one, and names the setting, whichever
  command or connection starts the job. Only new work that brings a
  `--max-usd` of its own still starts (`ccx run`, `ccx way --preset`, an MCP connection that has one). If you have `max_usd = false` or `""` for "no limit", write 0. A `[run]` that is no table (`[[run]]`), which hides the cap
  written in it, is treated the same.
- `ccx doctor` has a row, "cap of a job", when `[run] max_usd` or `[run] max_tokens` cannot be read, and `ccx config get` says so.
- An AI that replaces a cap that cannot be read, or names one for a job while it is there, counts as raising it: you are asked
  or told, as for a higher cap.
