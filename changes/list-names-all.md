- Account for a background job between returning its ID and writing the first run record. The workbench and
  `ccx now` show a pending start or report an incomplete scan. The regular page keeps starts separate from its
  30 recent tasks, retains older running tasks and their stop buttons, and identifies a process that exited
  before its first record. No action is offered on a start alone (#2167).
