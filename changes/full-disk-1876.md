- A disk that fills up while a sub-agent works no longer costs its answer: a run keeps 512 KB in its own folder, gives
  them back when the sub-agent has ended, and writes the record, the ledger row and the end of the output there. The
  receipt has the answer, `kind: env` with the full disk named (not "closed window, crash or kill"), and what to do
  after space was freed (`ccx resume RUN --env-fixed`, or `ccx verify`). Nothing is checked, retried, reviewed or handed
  to another agent on a full disk; a quota stop or a timeout keeps its own name and says `disk_full` too. With less than
  that much space, or none for what is written before the start, no sub-agent is started and one sentence says why
  (exit 3) instead of a traceback. If even the record cannot be written, the receipt says `not_saved` (#1876).
