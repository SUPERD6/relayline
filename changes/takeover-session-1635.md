- While another agent is being started in a run, the run's record no longer names that agent together with the session of the
  one before it. A ccx that died in that moment left a record whose `ccx resume` was sent to the wrong tool (#1635).
