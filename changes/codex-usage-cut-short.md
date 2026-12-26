- **What a stopped Codex sub-agent used is counted.** A Codex sub-agent (its own, not one ccx started) that was cut
  short before Codex wrote its running total counted as nothing: a run with 1,100 tokens of its own and 19,345 of its
  sub-agent's went on past `--max-tokens 20000`, and the report left them out. Its single requests are in the file and
  now count where no total covers them, once, on their own day and model. `ccx stats` and `ccx report` also dropped the
  whole usage of a sub-agent that began with its parent's history and counted from zero again. All of them now use one
  reader. Compressed session files are read once more after the update. A recent session of Codex's own `/review` no
  longer keeps ccx from reading what Codex used.
