- Tests: the quota tests for a named model use only their two stand-ins, whatever assistants the machine has on PATH
  (#2216). The evaluation cleanup test waits for its own child and command line to show in the process list instead of a
  fixed second (#1344). The session-start test with two busy locks checks the lock waits with a clock of its own, and no
  longer needs the whole start to fit in two seconds on a busy runner; hook defaults are unchanged (#2278).
