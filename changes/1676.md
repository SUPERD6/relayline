- Before it gives out work, ccx looks at the settings a repository brings itself for the AI tool that would start there
  (hooks, MCP servers, plugins, command rules). A read run of Antigravity or Gemini, which cannot leave them out, waits
  until a person has looked: the refusal names the files and what they start, `ccx held . --kind <tool> --ok` in a
  terminal allows them as they are, and a changed file asks again. A read run of Codex starts without them where the
  repository has a `.codex` folder (`[codex_subagent] read_ignore_repo_settings`, on), as Claude's already did.
- A write run says in one line what these settings name and goes on, except when an earlier run of ccx changed them and
  no person has looked since. A new agent adapter has to say which such files it loads.
