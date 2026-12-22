- On Windows, `ccx_run` over MCP could be refused with "this AI is doing the ccx job …" for an AI outside any job: a
  number of an ended program further up had been given to a job's process. A process that began after the one it is said
  to have started is no longer taken for its parent. An AI inside a job is held back as before, also when a start time
  cannot be read or the clock was set back since the job began (`started_by.clock` in the run's record tells).
