- A job goes on from one vendor's agent to the next until one of them does it: each has one turn, whatever stopped the one before
  (its quota, its program, its model at capacity), the review's fix round included. Before, one move was all a job had, and it
  ended when the second one was out of quota as well, although a third was set up.
- It stays one job with one cap. The first line says who had it and why each stopped, e.g. `reassigned claude (out of
  quota)→codex (out of quota)→antigravity` (`went_through` in the receipt, `moved` in the MCP job tools). When all are out,
  `quota_no_switch` says how each ended and the earliest reset among them.
- An agent that turns out to be logged out is passed over as well, the first one included: the next vendor is asked, and `needs_login`
  (receipt, first line, `ccx_show`) says who has to be logged in, also when the job got done. One that ran out of time is not
  left: it may still be writing. Fixes #1910.
- In a fix round the vendor that reviewed the job comes last instead of never. When it goes on, its review counts no more
  (`review_void`), and the fix is reviewed by one that wrote nothing of it, or counts as not reviewed. After a quota stop the
  fix round now moves whoever wrote it; after a sudden stop still only between the agents `defaults.crash_fallback` names.
- Unchanged: a resume or a fix round does not leave its first agent because a model is at capacity; `--no-fallback` stays with its agent, agents paid per token never take over, nobody weaker than the model you named goes on.
- **When you upgrade:** without a cap (`--max-usd`, `[run] max_usd`) one job may in the worst case be tried by every tool you have set up,
  each once. `defaults.capacity_fallback` still stops after two switches of an agent's own, but then another vendor is asked.
  Tried with fake CLIs only.
