- Internal: seven more wrong-way imports are gone, behaviour unchanged. Running a helper program and reading its text
  (`doctor`) moved to `ccx/osproc.py`; the marked blocks in AGENTS.md / CLAUDE.md (`sync`) to the new `ccx/marked.py`; the
  check of variable names (`childenv`) to `config`; which repository a linked worktree belongs to (`workbench`,
  `workbench_history`) to `gitpaths`; `exit_ok` (`delegate`) to `assessment`; the last reading of an approved piece
  before it lands (`grant_actions`) to the new `ccx/grantcheck.py`; and the checkpoint counts of `ccx_progress`
  (`handoff_store`) to `mcp_handoff`. Seven wrong-way imports fewer (#1589).
