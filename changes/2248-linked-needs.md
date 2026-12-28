- The API now shows questions from a catalogued Git worktree before its first run, under the main project (#2248).
  The question names its worktree, and answers go to that queue even when another has the same question number.
  If the command could select a different queue, the API withholds it and does not restart the list on answer.
  A damaged attempt or a conflicting claim on a run marks the needs list as incomplete. Other pieces stay visible.
