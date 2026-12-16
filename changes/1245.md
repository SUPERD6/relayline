- Adapters say what the core used to spell out per tool name (#1199, step 2): `label`, `login_files`, `login_env`,
  `login_how`, `lead_env` and `session_env`, each with a default (an empty one makes ccx skip that item). `ccx doctor`
  and `ccx setup` take login hints and the login-status command from them, the login evidence reads the files or
  variables they name, the lead is recognised by the variables a tool says it sets (the last added first, so dsh,
  Claude Code, Codex as before), and the memory blocks name tools by their labels. `config.DELEGATE_AGENTS` is the one
  list of agents (`agents.NAMES` is it). With Claude Code and Codex installed every line `ccx setup`, `ccx doctor`,
  `ccx sync` and the lead checks print is unchanged (compared with a recording made before the change).
- Antigravity CLI: `ccx doctor` checks its login with `agy login --status` and tells a signed-out user to run
  `agy login` (it told them to run `antigravity`, a program that does not exist). From the official pages; not run
  against a real `agy`.
- `ccx setup --yes` with only a tool that cannot lead installed (Gemini CLI or Antigravity CLI alone) no longer stops
  at step 1 with exit code 2: it says what does not work with that tool (no lead, no quota reading), suggests a first
  delegation to it, and for a tool that ships no model says how to give one. Its first step no longer says a missing
  Claude Code or Codex is "needed for that direction".
- `ccx sync` links skills only into tools that are installed, as memory and hooks already did (#691): with Codex
  alone it no longer creates `~/.claude/skills`. Existing links are left as they are.
- `ccx agents` adds `unavailable` (e.g. `["lead", "quota"]`) to a tool that lacks something; Claude Code's and Codex's
  rows are unchanged.
