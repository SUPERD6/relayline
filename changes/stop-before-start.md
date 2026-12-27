- `ccx stop <run_id> --abandon` while the job is still getting ready (it waits up to 5 seconds for the project's remote,
  for example): the AI is not started any more. Before, it started all the same, and as the closed record did not name
  it, a later `ccx stop` could not find it. One that starts in that very moment is ended.
