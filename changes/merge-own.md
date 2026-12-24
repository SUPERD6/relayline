- `ccx autonomy merge RUN --project NAME`, and the merge at the end of `ccx run --project`, go by every project the run's
  folder belongs to and by NAME: the strictest level, leave to merge and rules on approval. A run in a folder that neither is
  nor lies in a listed project is not merged, also when only a package inside its repository is listed; the answer says
  what to add to `projects.roots`.
- `ccx run --project` and jobs through MCP in a linked worktree that is listed by itself go by its repository's level too,
  its own `.ccx/autonomy.toml` included.
