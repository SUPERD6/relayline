- **What a request costs is its own price in more places.** Haiku 5.5 takes five times the price for a request over
  100,000 tokens, and a cache kept for an hour costs 2x to write (five minutes: 1.25x). `ccx lead --suggest`, `--cache`
  and `--hint`, `ccx ab done`, `ccx verify --builtin --agent-id`, the helpers on the token page, the "do it yourself"
  estimate of `ccx route` and "one model rung down" in `ccx report` now count both; a model without a known price is
  shown as unknown (`null`), not as $0.
- **`ccx lead --suggest` reads what a reply used in the end.** Claude Code writes a reply as several lines and the
  first one has only the start of its output; the last one is taken now.
- **`ccx trial`: a turn of the lead counts for one task.** With two tasks open at once, the turns in both times were
  counted twice; they count for the one that began last. A self-run in whose time another task began is left out of the
  comparison and says why. So is a self-run row of an older ccx where its price may be too low (a model that takes more
  for a long request) or where it may have the turns of a task around it. `ccx report` compares with the same self-runs.
- **A Codex helper that repeats the inherited total keeps its own use.** The total it began with, written again before
  its first answer, ended the part copied from its parent, and its real use read as nothing.
- **`ccx way --stats`: a piece another agent carried on is one piece**, as in the costs, not two.
