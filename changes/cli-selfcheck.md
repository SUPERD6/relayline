- Experimental, off by default: `ccx doctor --self-check [AGENT]` runs Claude Code and Codex against a pretend service on
  this computer (no login, no quota) and says whether ccx's options are still accepted, the answers readable and read-only
  work read-only. With `ccx config set routing.self_check on` it happens in the background after an update, and a tool that
  failed gets no new work until it passes; read-only work is refused to one whose read-only limit does not hold (#1877).
- The run record of a failed attempt says what the program ended with (`exit_code`).
