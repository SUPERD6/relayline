- `ccx relay capture` now warns once per workspace (stderr + `warning` in the notice) when the Git repository does not ignore `.ccx/`,
  and says how to ignore it (`.gitignore` or `.git/info/exclude`). It never edits those files, stays silent outside Git, and
  the command still succeeds. Packets were already protected by `.ccx/relay/.gitignore` (#681).
