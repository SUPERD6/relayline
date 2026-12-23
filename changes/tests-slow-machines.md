- Tests: the first request to a browser that was just started gets the time that is left of its 60 s start-up instead of
  5 s of its own, which a cold browser on a busy machine could exceed (#1758).
- Tests: the queue test in which a dependent piece starts beside a slow one no longer depends on how fast the machine
  is: the slow piece ends after the dependent one has ended, instead of after one second (#1764).
