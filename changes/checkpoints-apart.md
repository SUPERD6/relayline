- task-checkpoint: a change of a task is read, made and written under one lock, so two windows no longer undo each other's
  finished steps; `brief` and `status` only read (#2094).
- task-checkpoint: the code saved with a step is that of the worktree you are in, not of the main one that holds the task
  folder. When git could not save it, the command says so and the step has no snapshot (#2095).
- `ccx batch`: checkpoints of tasks in different projects each go to their own project (#2096).
- `ccx task resume` goes on only from a run of the project the task is in. When there is none it starts nothing and names the
  others under `not_of_this_project` (#2097).
- Kept: every command and option of the script and of `ccx task`; an older copy of the script in a hub still works.
