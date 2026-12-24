- A disk that fills up while a sub-agent works no longer costs its answer: a run keeps 512 KB in its own folder, gives
  them back when the sub-agent has ended, and writes the record, the ledger row and the end of the output there. The
  receipt has the answer, `kind: env` with the full disk named (not "closed window, crash or kill"), and what to do
  after space was freed (`ccx resume RUN --env-fixed`, or `ccx verify`). That run then starts no check, review, retry or
  other agent; a check that failed while the disk was full is no verdict on the work. A read run that had answered stays
  `ok`, a quota stop or a timeout keeps its own name, and both say `disk_full`. If even the record cannot be written, the
  receipt says `not_saved`. Without space for a start no sub-agent is started and the message says so (exit 3) instead of
  a traceback; `ccx batch` still gives the other pieces' receipts, and `ccx q run` stops there with the piece as it was.
  `undo.json` is replaced in one step (#1876).
