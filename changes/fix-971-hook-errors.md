- A hook step (`ccx turn`, `ccx mem delta`, `ccx lead --hint`) that fails and is skipped, and damaged records a hook
  skips, are now counted: one line each in `ccx/hook-errors.jsonl` (time, command, step, exception type, count; no
  message, record or path), shown by `ccx doctor` as a `hook errors` info row for the last 7 days (#971). Hook output
  and exit codes are unchanged. With relay on, a folder that is no Git workspace is no longer treated as an error.
