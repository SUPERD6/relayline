- **An agent that stops dead is taken over.** When a sub-agent's program ends without a result (killed, crashed, never
  came up) and has no rung of its own left, another vendor's agent goes on once from the files as they are, also in a
  review's fix round (also after a quota stop there). It is not started while something the first one started still
  runs, it is never the one that reviewed the job, and `--no-fallback` or `ccx config set defaults.crash_fallback false`
  keeps the old behaviour. The result says who went on, or why nobody did (`takeover`).
- **Whoever takes over is told how far the job got**: the task plus a relay packet of at most 4000 characters (files
  changed per git, the last check, what the review found), now also after a quota stop. `ccx/relaypack.py` is the one
  place that builds it. Tested with fake CLIs only.
