- The API now shows questions from a catalogued Git worktree before its first run, under the main project (#2248).
  The question names its worktree, and answers go to that queue even when another has the same question number.
  If the command could select a different queue, the API withholds it and does not restart the list on answer.
  A damaged attempt or a conflicting claim on a run marks the needs list as incomplete. Other pieces stay visible.
  When accepting work from a queue, the API checks the original folder and uses the run ID so another queue's
  piece with the same number cannot be accepted in its place. Copies started in a subfolder and later added to
  the checkout's queue still go through its merge checks. If ownership is unclear, acceptance stops.
  The API checks the subproject's Git checkout on each refresh. Spending reminders that cannot offer a safe
  retry command also name the worktree.
