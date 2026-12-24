- `ccx autonomy merge RUN` and the merge at the end of `ccx run --project` go by every project the run's folder belongs to:
  the strictest level, leave to merge and rules on approval. `--project NAME` asks NAME as well, never instead, and a name
  that is not in the list is an error. The answer names who does not allow it.
- `ccx autonomy merge` merges nothing for a run in a folder that neither is nor lies in a listed project; it says what to add
  to `projects.roots`. A run's record says which folder it was given in (`given_in`), so that a package inside a
  repository is asked as well as the repository.
- `ccx run --project` and jobs through MCP in a linked worktree that is listed by itself go by its repository's level too,
  its own `.ccx/autonomy.toml` included.
