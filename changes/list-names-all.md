- Account for a background job between returning its ID and writing the first run record. The workbench and
  `ccx now` show a pending start or report an incomplete scan. The regular page keeps starts separate from its
  30 recent tasks, retains older running tasks and their stop buttons, and identifies a process that exited
  before its first record. Starts follow the task's seat or inherited label. They do not add or reorder
  project choices, expose a queue or board, or change the handoff folder. If the selected project disappears,
  the page keeps the draft and asks for a new selection before previewing another command (#2167).
