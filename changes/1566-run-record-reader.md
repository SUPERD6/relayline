- Every reader of a run's `run.json` now goes through `ledger.py`, which tells "there is no such record" from "it is
  there but cannot be read" (#1566). Windows refuses to open the file for the moment its run replaces it; about a dozen
  readers took that for "no record".
  - `ccx undo --apply`, a grant for it and the page's Undo button no longer take such a record for "not running". They
    read it again, and when it stays unreadable they refuse, name it and change nothing, as long as its run gave a sign
    of life within the last 10 minutes. A record that stays damaged or locked without one does not block an undo.
  - A review of a fix round whose first task cannot be found because of such a record says so to the reviewer and in
    its notes, instead of silently judging against the list of issues.
  - The page says that a run's record cannot be read instead of "no ccx run", counts such records above the run list,
    and shows child sessions as unknown instead of none, or of a resumed run's children counted twice.
  - Not yet: `ccx doctor --backfill-kinds` and the search for a step's earlier runs by `ccx task resume`, which
    still skip such a record.
