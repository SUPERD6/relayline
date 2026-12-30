- MCP: `ccx_run` with `after` no longer goes on with a piece that its list (`ccx q`) goes on with by itself, such as one
  that met a usage limit half way. It did, and the list then did the same work once more. It now says so and names the
  command of the list, as the page did already; a piece the list let go of, and any other job, goes on as before (#2315).
- `ccx discuss --b "question"` (`--bg` written short) started itself in the background again and again without the
  discussion ever beginning. It now goes to the background once, and a question that has `--b` in it keeps its words
  (#2331).
