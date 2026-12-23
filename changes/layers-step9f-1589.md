- Internal: each AI tool's own file no longer needs `ccx/runners.py`, so a new tool can be added or taken out without
  touching the others: a group of 11 files that all reached each other is gone (`python scripts/layers.py --stats`, counted
  without the listed wrong-way imports). Behaviour unchanged (#1589). What moved:
  - finding a tool's program (`find_bin`, `missing`, `bin_argv`, `cli_version`, `command_name`, `path_bin`) from
    `ccx/runners.py` to `ccx/agents/__init__.py`;
  - what an adapter builds, asks and hands back (`Invocation`, `Outcome`, `classify`, `usage_dict`, `converse`,
    `ASK_TIMEOUT`, `ASK_IN_OWN_GROUP`, `decode_output`, `_json_from_text`, `match_hint`, `quota_hint` and the lists of refusal
    words) from `ccx/runners.py` to the new `ccx/cliparts.py`; stopping a process tree to `ccx/osproc.py`;
  - folding Codex's session files into usage and quota (`RolloutFolder`, `codex_parent`) from `ccx/usage.py` to
    `ccx/agents/rollout_codex.py`; reading DeepSeek's session files from `ccx/context_share.py` and Claude's latest user
    words from `ccx/user_words.py` to those tools' own files.

  **An adapter written outside this repository** must import these from the new places (`ccx/agents/_template.py` shows
  them). `ccx/runners.py` also no longer passes on `parse_*` and `*_invocation`: take them from the tool's own file. An
  adapter that still asks `ccx.runners` for them fails to load: `ccx run` says which name is missing, `ccx held` may only
  say that the module has no `ADAPTER`.
