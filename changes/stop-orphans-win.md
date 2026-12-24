- Windows: stopping a sub-agent (`ccx stop`, a time limit, a spending cap, Ctrl-C) also ends a program it started whose
  parent has already exited; until now that program kept running, with its files open, and could keep a stopped run
  waiting (#1885). It is the Job Object the acceptance check already has (#911). That includes a background service and a
  `ccx run --bg` it started, and a program that insists on leaving the job (`CREATE_BREAKAWAY_FROM_JOB`) does not start.
  A sub-agent that ends by itself leaves what it started running, as before.
- Ctrl-C while a sub-agent is still starting ends it; it used to go on although its run was closed as interrupted (#1885).
