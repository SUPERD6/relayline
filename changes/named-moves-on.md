- **Changed:** naming an agent no longer keeps the others out. The skills told the AI you lead with to add `--no-fallback` when you
  named one, so a job for "Claude" waited for Claude after it stopped. Now a name says who starts; `--no-fallback` is for "only this
  one", for a model that must not change (then `--no-escalate` too), and for now for a Codex you named yourself. Skills, `ccx run --help` and the MCP job tools say the same. A skill takes effect once it is
  installed again (`ccx sync`, or the plugin's update).
- **New:** `only_to` in the MCP tool `ccx_run`: no other AI goes on with this job (as `--no-fallback`), nor with what goes on from it; the plan and the start answer show it.
