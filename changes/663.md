- Docs: the FAQ, both site pages and SECURITY (English and Chinese) no longer say a sub-agent's edits "stay in the
  task folder". They now say Codex stays inside its workspace sandbox, Claude's allow-list is not a sandbox (its
  `git`, `python`, `npm`, `node` commands can write outside the folder), and recommend `--worktree` or `--mode read`
  for untrusted repos. A test keeps the old wording from coming back (#644).
