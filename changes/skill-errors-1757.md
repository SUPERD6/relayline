- A quota fallback goes on when the installed task-routing copy breaks in any way, not only with a `TypeError`: a
  `KeyError` in its `unavailable()` used to end the run instead of starting the next agent. A model it cannot mark as
  missing, or whose learned state it cannot read, is still swapped (without the price table there is no swap, and that is
  said). A price table or learned state it cannot read no longer drops the fallback's pick, the
  comparison by ability or the steps to climb without a word: stderr and `route.routing_error` (for the fallback's pick
  `route.fallback.routing_error`) say what broke (#1757).
- A price table without rungs, or with a damaged one, counts as one that cannot be read, wherever it is asked for. Before,
  it could end a run in a traceback, also after the work was done: the answer was lost and the run stayed `running`. Its
  cost is now unknown (#1757).
- `--minutes` with a learned state that cannot be read, or a rubric the installed copy breaks on, stops with that sentence instead of a traceback, and `ccx q run`
  does not count it as a failure of the piece (#1757).
- Work at `--risk critical` and reviews keep the rule that no effort whose ability is only guessed is used when the
  installed copy's price table cannot be read or is too old to have that effort: ccx's own table is asked then. Before,
  such work started at `low` and nothing said so; a table or state that broke later ended a critical run in a traceback
  before it started (#1759).
- "The fallback is picked by tier" is no longer said when nobody can go on, and `ccx q run` does not repeat what an older
  copy "did not consider" for a pick that a resumed piece does not use (#1757).
