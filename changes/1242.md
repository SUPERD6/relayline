- Experimental: `ccx way --preset NAME --yes` now runs the preset: plan, build and review (one fix round in the
  build's own session, then one more review), each stage pinned to its agent, model and effort (no fallback, no
  other reviewer, no review of ccx's own on top). Whether the next stage starts is `assessment.why_stop` of the one
  before; the first stage that does not pass ends the pipeline, and the result says where, why, which runs changed
  which files and what it cost (unknown costs said, never 0). Before it starts it prints the lineup, each stage's
  source and `[pays per token]` stages; without `--yes` nothing runs ($0, exit 1, `needs_yes`). A preset with a docs
  stage is refused before it starts (a later change). Earlier stages' output reaches later ones in a reference
  block with a random end marker. Runs carry `pipeline` ({id, stage}), kept on `ccx resume`, and are left out of the
  first-time-right table that steers `ccx way` without `--preset`. `[run] max_usd` is read as the whole pipeline's
  cap. Receipts are in `<hub>/ccx/ways/<pipeline id>/`. Going on after a stop and undoing a whole pipeline come in a
  later change (#917).
- Pinned runs (#917): Codex's own sub-agents are given the pinned model; a model the account cannot use stops with
  words that say it was pinned (no `--model` advice); `ccx resume --model` of a pinned run cut off before its first
  attempt keeps the effort.
