- Fix: the review fix round now keeps the first round's `--no-subagents`, `--subagents N`, `--budget` and `--mcp`
  (they fell back to the defaults, so a `ccx batch --merge` run, which starts no sub-agents, got a fix round that could).
  `--parallel` is not passed on (it only adds a sentence to the brief); `ccx resume` is unchanged (#1068).
