- A finished Claude review is named and counts as independent again. Claude Code says in every answer when its usage
  window ends; ccx kept that as "retry after" and read it as a sign that the review had failed, so the receipt said
  `unknown:unknown:unknown` and an automatic merge refused the run. The time is now kept only when the limit is what
  stopped the run, so a Claude run that timed out without meeting it no longer tells you to wait for it (#1677).
- When it is not known who reviewed a job, no other agent takes over its fix round after a sudden stop or a quota stop
  (`defaults.crash_fallback`, off by default): it could be the reviewer, who must not write the fix it asked for. The
  run says so (#1677).
