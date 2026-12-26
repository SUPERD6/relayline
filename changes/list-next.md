- A piece of a list with your yes (`ccx q nod`) is tried three times, and twice with the same error, counting each
  start of an AI (the round that answers a review belongs to the try it corrects). A stronger model that ccx called in
  within one run did not count, so a piece could start six.
- `ccx batch` and `ccx q run` no longer start a task that somebody else is doing right now, as `ccx run` does not. The
  row says which run does it (`same_task`); a piece of a list stays open. A task that ended within the last hour runs
  again, and the answer of each way to give it out names the run that did it (`done_before`).
- Two `ccx task resume` of one step at the same time start one AI, and none starts while that step's run is at work.
- Pieces of `ccx batch` that change files in a folder with uncommitted changes take turns; two AIs worked in it at
  once. So do those with `"worktree": false` and those in a folder that is not in git, which have no copy of their own
  either. One that waits keeps its place among the `max_parallel`. With everything committed each still gets a copy of
  its own, and they run at the same time.
- A piece that failed, was given to a stronger model and then met a usage limit in the same run had that failure
  forgotten: it could fail again after each reset without end. Work that goes on in its conversation, and the last
  try, no longer fall back to a weaker model.
- Your yes to an AI's first change in a project (`ccx held FOLDER --kind first --ok`) starts the list that waited for
  it.
- `ccx q run` says when the record of a run is damaged, as it does when it may not read it. It took the piece for one
  that had no run.
