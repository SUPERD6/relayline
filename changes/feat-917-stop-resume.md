- `ccx stop w-<id>` and `ccx resume w-<id>` (experimental, effect Unknown; #917 step 5): stop a `ccx way --preset`
  pipeline at the stage running now, and go on from there later. The stages that passed are not run again; a stage
  cut off in its run continues that run's session; the plan, the review's verdict, the cost so far and the pinned
  models carry over. The record is written at the start and the end of every stage, so a pipeline cut off by Ctrl+C,
  a closed window or a killed process can go on too. Before going on, changes to the working tree since it stopped
  and a stage still to come that would now be done by someone else are listed and nothing runs ($0); the new
  `ccx resume --yes` (pipeline ids only) accepts them, after running `--check` on the tree first when one was given.
  The docs stage's "documentation only" adds up over its runs across resumes. A usage-limit stop says when the limit
  resets and how to go on. A second `ccx resume` of the same pipeline is refused while one runs. The pipeline's
  receipt now prints the resume command and the `ccx undo` commands in order. `ccx stop` / `ccx resume` with a run id
  are unchanged.
