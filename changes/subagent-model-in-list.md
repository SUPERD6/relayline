- When `security.allowed_models` limits Codex, ccx always gives Codex a listed default model for its own sub-agents: the
  run's own, or with quota tight the next listed one down. It gave the next one down with quota tight, listed or not,
  and otherwise none, so that Codex chose. An `agents.default_subagent_model` of your own does not count then. Without a
  list, or when the list does not name Codex, nothing changes. Codex can still name another model when it starts one.
