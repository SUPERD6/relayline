- The shared API can list jobs, show their details and preview an in-place undo without loading either web page
  module. The API and the pages still use the same run filters and checks on what the undo would touch (#2234).
- API, page and grant previews stop if an earlier undo or accept was cut off while a file was moved away. In a terminal,
  `ccx undo RUN` can still put a missing file back before listing what an undo would change.
- Previewing an undo of staged changes no longer creates a Git blob for the proposed result.
- Account for a background job between returning its ID and writing the first run record. The workbench and
  `ccx now` show a pending start or report an incomplete scan; `look` of the shared interface names it in
  `starting`, and the chat page says that it is getting ready. The overview keeps starts separate from its
  30 recent tasks, retains older running tasks and their stop buttons, and identifies a process that exited
  before its first record. Starts follow the task's seat or inherited label. They do not add or reorder
  project choices, expose a queue or board, or change the handoff folder. If the selected project disappears,
  the page keeps the draft and asks for a new selection before previewing another command (#2167).
- The task box on a conversation page of a linked worktree now sends to the repository, as the project list and the
  note in the preview say. Before, it ran in that worktree while the list showed another name. To work in a worktree,
  open the page with `ccx ui --overview --project FOLDER` or name `--cwd` in a terminal.
