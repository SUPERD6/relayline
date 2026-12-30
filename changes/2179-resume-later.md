- Experimental `ccx resume RUN "next" --when-done` queues a follow-up while a standalone run is busy (#2179).
  Inspect pending turns with `ccx show` or `ccx q ls`, cancel with `--cancel-follow-up` and recover after a restart
  with `--drain-follow-ups`. A stopped, unfinished or unapproved job holds the queue. Tested with fake CLIs.
