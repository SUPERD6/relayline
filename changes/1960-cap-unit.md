- When a queue piece reaches its token cap, the page, queue and receipt suggest `ccx resume` with
  `--max-tokens` and explain that the piece stays stopped until the person checks and marks it done.
  The page used to offer the token count as dollars, and `ccx q run` does not accept a token cap (#1960).
