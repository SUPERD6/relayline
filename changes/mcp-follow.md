- **`ccx_show` says what a running job is doing** (MCP job tools, experimental): one sentence in `step`, what the finished
  steps cost (`usd_so_far`) and the spending cap (`usd_cap`). A job cut short by its cap says what did not run (`cost_cap`).
- **What is new since the last look.** `ccx_show` without an id gives an `upto`; sent back as `since`, it returns only the
  jobs whose state changed and new notes, and with `wait` it returns as soon as there is something.
- A finished job whose review could not run is `done` with that review shown, no longer `partial`.
- `ccx_show` names the AI at work after a takeover, also when a model was at capacity (`moved` tells from whom,
  `not_moved` why nobody took over), counts the seconds from the start of the job
  also during its fix round, and lists both reviews under either id; a job cancelled at its start is kept while something
  it began may still run (#1682).
