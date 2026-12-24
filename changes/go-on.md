- Experimental, off as shipped, Windows: work that a usage limit stopped goes on by itself when the limit is back (the computer is
  woken for it while plugged in), and work that a restart or a power cut ended goes on when you sign in (`run.go_on`, [docs/go-on.md](docs/go-on.md)).
  ccx leaves an entry in the Task Scheduler while such work is there (a second one while it waits for a limit), and none otherwise. Receipts say when a run goes on by itself, or that it did.
- Experimental, off as shipped, Windows and macOS: while a run is at work and the computer is plugged in, it does not go to sleep by itself (`run.keep_awake`).
