- Windows: a program that a failing agent left running is ended also when `ccx stop` is first seen while ccx reads the agent's
  answer. ccx had let go of those programs just before, and they ran on unseen (#2330). Not yet: a
  stop that comes later still, or that meets an answer which is fine. On Windows nothing names those programs then.
- While an agent still runs after its run is over, nothing more is started beside it: not its own next step in a write run (a
  stronger model, say), not the later runs of `ccx batch --merge`, not the docs stage of `ccx way --preset`. The receipt's `needs_lead`
  names it (#2148).
- `ccx q run` says in `needs_lead` what a piece left running, as `ccx show` does (#2065). Stopping a project names what a
  piece left that its list had only just started (#2136).
- MCP, stopping a job whose late review is going on: the answer says when that review had already ended, when a fix may still
  start (`ccx stop` says so too, and exits 2), and when no stop was sent because the fix runs on another computer (#2343).
