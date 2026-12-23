- `security.allowed_models` now also holds for the model ccx gives Codex's own sub-agents when its quota is tight: the
  next one down that the list has, else the run's own model. It was the next one down, listed or not. Without a list,
  or when the list does not name Codex, nothing changes. Codex can still name another model when it starts one.
