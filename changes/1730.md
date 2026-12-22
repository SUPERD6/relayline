- Over ACP: a run ends at once as "quota" when the program says that the service refuses because the quota is used up, instead of waiting
  while it retries (told only to slow down, after 90 seconds without an answer). Antigravity 1.6.2 does not say so; it is asked, as before.
- Over ACP: most keys that a service repeats become `[key]` in the run's log and its error: the ones ccx gave the program, and what looks like one.
- Over ACP: when a turn ends as "cancelled" because ccx refused a request, the agent is told to finish without it, as after any other
  refusal; a mode that the program changes before the task is sent ends the run; a run that had its task and never
  said what it used counts as unknown, not as free, also when its quota or its login runs out after it had worked.
