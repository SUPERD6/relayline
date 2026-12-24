- `ccx autonomy merge RUN --project NAME` goes by the project the run was in and by NAME: the stricter level, leave to merge
  and rules on approval of both. A run whose repository is not in the list of projects is not merged; `ccx projects scan`
  lists it.
- `ccx run --project` and jobs through MCP in a linked worktree that is listed by itself go by its repository's level too.
