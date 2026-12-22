- Over ACP (Antigravity when it is in `[acp] agents`): a run ends at once as "quota" when the program says that the service refuses because
  the quota is used up, instead of waiting while it retries (told only to slow down, after 90 seconds without an answer).
- Over ACP: a key that a service repeats in an error is replaced by `[key]` before anything is kept, when ccx was given it or it looks like one.
- Over ACP: when a turn ends as "cancelled" because ccx refused a request, the agent is told to finish without it, as after any other
  refusal; a mode that the program stops reporting ends the run; a run that had its task and never said what it used counts as unknown,
  not as free.
