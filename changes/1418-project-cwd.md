- `ccx project --cwd DIR status` and `compact` now look up the project from DIR. A missing directory or a file
  returns an error instead of risking a write to the calling project (#1418).
