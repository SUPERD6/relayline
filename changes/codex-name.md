- **Changed:** a Codex you named is no longer kept apart from the rule for every agent: the name says who starts, and when its
  quota is used up or it is logged out another agent may go on. The skills, `ccx run --help` and the docs now also
  tell two wishes apart: "Codex only with this model" is `--no-escalate` alone, and others may still go on; "only this
  model, or the job waits" is `--no-escalate --no-fallback`. The MCP tool's `only_to` is for the second kind only. Codex ending midway is as before (`defaults.crash_fallback`). A
  skill takes effect once it is installed again (`ccx sync`, or the plugin's update).
