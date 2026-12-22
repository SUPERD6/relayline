- **`ccx_show` says what a running job is doing** (MCP job tools, experimental): one sentence in `step`, what the finished
  steps cost (`usd_so_far`) and the spending cap (`usd_cap`). A job cut short by its cap says what did not run (`cap_reached`).
- **What is new since the last look.** `ccx_show` without an id gives an `upto`; sent back as `since`, it returns only the
  jobs whose state changed and new notes, and with `wait` it returns as soon as there is something.
- A finished job whose review could not run is `done` with that review shown, no longer `partial`.
