- The API now shows questions from a catalogued Git worktree before its first run, under the main project (#2248).
  The question names its worktree, and answers go to that queue even when another has the same question number.
  If the command could select a different queue, the API withholds it and does not restart the list on answer.
  A damaged attempt or a conflicting claim on a run marks the needs list as incomplete. A partial read no longer
  offers to resume a queued run separately. Other pieces stay visible.
  When accepting work from a queue, the API checks the original folder and uses the run ID so another queue's
  piece with the same number cannot be accepted in its place. A copy adopted by the checkout or a subproject
  goes through the checks of the queue that adopted it. Earlier rounds merged by a different queue in
  that checkout do not block the next one. If ownership is unclear, acceptance stops.
  A queue that cannot verify its checkout during recovery keeps its pending run. A verified subproject
  can continue work in its own copy after a terminal resume or a `run --after` handoff with a new
  label. The API checks the folder and copy across rounds and recognises retries within one run.
  A new queue runner must continue the same piece in the same copy. The API and MCP check that
  the fix they follow belongs to the original dispatch. Dismissing an earlier round keeps its
  follow-up visible. Even before the runner and source folder were recorded, the API checks which
  listed queue holds that exact run and copy. Conflicting claims prevent a separate start. Changing the
  owning folder invalidates an earlier acceptance preview.
  A hand-written `q:` label alone does not make a copy a queue job.
  Folders that cannot be quoted safely in a terminal command can still be passed directly to the merge.
  The API checks the subproject's Git checkout on each refresh. Spending reminders that cannot offer a safe
  retry command also name the worktree.
