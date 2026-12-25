- Experimental, off as shipped, Windows: work that a usage limit stopped goes on by itself when the limit is back (the computer is
  woken for it while plugged in), and work that a restart or a power cut ended goes on when you sign in (`run.go_on`, [docs/go-on.md](docs/go-on.md)).
  ccx leaves an entry in the Task Scheduler while such work is there (a second one while it waits for a limit), and none otherwise. Receipts say when a run goes on by itself, or that it did.
  When every vendor that had the job is out, it waits for the first that is back, and stays one job with one cap.
- Experimental, off as shipped, Windows and macOS: while a run is at work and the computer is plugged in, it does not go to sleep by itself (`run.keep_awake`).
- Fixed: a `ccx resume` of a run that ended before it had a session sent only the task as first given; what was asked in later follow-ups
  (a review's findings, for a fix round) goes with it now. In a fix round the next vendor's model has to be as able as the one the job began
  with (or climbed to since), not as the last one's. The daily report no longer counts a change of vendor again in the fix round after it.
