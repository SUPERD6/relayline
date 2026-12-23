- Internal: each AI tool's own file no longer needs `ccx/runners.py`, so a new tool can be added or taken out without
  touching the others: 11 files that all imported each other are now zero. Finding a tool's program (`find_bin`,
  `bin_argv`, `cli_version`, `command_name`, `path_bin`) moved from `ccx/runners.py` to `ccx/agents/__init__.py`;
  what an adapter builds and hands back (`Invocation`, `Outcome`, `classify`, `usage_dict`, `converse`, the refusal
  words) to the new `ccx/cliparts.py`; reading Codex's parent links to `ccx/agents/rollout_codex.py`; Codex's, DeepSeek's and
  Claude's own reading helpers from `ccx/context_share.py` to their own files. An adapter written outside this
  repository must import these from the new places. Behaviour unchanged (#1589).
