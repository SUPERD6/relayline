- A DeepSeek fix round no longer climbs onto the Claude that reviewed the work, nor onto any other vendor when it is not
  known who reviewed: the reviewer must not write the fix it asked for. `rung_why.changes` names the rung left out. A
  first run climbs as before (#1687).
- When no rung is left for a fix round (today's budget is used up, or what is left is not installed), the finished run and the review's issues are
  returned with `fix_round_not_started`; before, the whole command ended with only the budget error (#1687).
