- **An agent that is stuck without output is replaced.** With `run.stall_minutes` set, ccx ended such an agent and the job stopped there.
  Now another agent that `defaults.crash_fallback` names goes on from its files, each once a job and under the one cap, when it is
  certain that the stuck one is over: nothing it started still runs, and ccx could look at everything. Otherwise the job stops as
  before and `takeover.not_switched` says why. `--no-fallback` still stays with its agent, a time limit (`defaults.timeout_sec`) still
  moves nothing, and `run.stall_minutes` is still off as shipped. Under `dispatch.cheap_first` a stuck agent whose programs still run
  gets no next rung either, and one that may delegate itself (`defaults.max_depth` above 1) is never over for certain. Tried with fake CLIs only.
