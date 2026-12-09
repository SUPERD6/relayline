- `ccx batch` now says when a plan's tasks name `deps` / `depends_on`: it does not read them (tasks still run
  together as before), so the output gets a `deps_ignored` entry (`ids` of those tasks + `why`, pointing to
  `ccx q add --plan`, which does wait for dependencies), next to `shared_folder` / `stale_base`. A plan without
  dependencies prints exactly what it did. The `ccx q add --plan` docstring no longer reads as if `batch` honoured
  `deps`; `docs/install*.md` and the agent-delegate skill say so too (#928).
