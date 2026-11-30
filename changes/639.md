- eval: the baseline comparison's two arms, opt-in (`p4_long_session.py --arms self,ccxroute --claude-isolation ccx-home
  --neutral-prompt`, new `scripts/eval/baseline_arms.py`). `self` runs in a fresh, empty `CLAUDE_CONFIG_DIR`;
  `ccxroute` in a fresh home holding only ccx's install (R7 `install_ccx_home`) with `lead.route_map = true` in its hub.
  Both get the same neutral prompt (common text plus brief) and the same lead command line (skills allowed, `Skill`
  tool, session file kept, `--strict-mcp-config` kept, no `Agent`), lead cap $1.5 each, `ccxroute` sub-agents another
  $1.0, one lead session per task. The dry run prints each home's file list with SHA-256, the routing rule text,
  `PROVEN_CELLS`, the complete argv, prompt SHA-256 and caps; result rows add a `baseline` block (tokens per request
  split into new input / cache read / cache write, `ccx` calls by sub-command, dispatches, the home as the lead found it,
  the skills the init event listed) and mark a row invalid when `self` has any ccx or `ccxroute` lacks ccx's skills.
  Nothing changes for the existing arms, defaults or output; `ccx/` is untouched (Fixes #629).
