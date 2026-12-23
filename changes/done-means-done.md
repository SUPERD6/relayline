- The one-line receipt of a run whose sub-agent said that only part is done ends in `status=partial ok?` also when its
  check passed; it said `ok=true` (#826).
- A yes given after a `ccx q accept` that was cut off before its check ended no longer makes that merge count as a
  checked one: the verdict is written, `not_merged` says which command runs the check, and what waits on the piece
  starts only after it (#1521).
- A yes to an older repair of a rejected piece no longer approves the piece when a newer run of it exists, or when that
  one cannot be read: `not_updated` names the run to look at. A repair started again from the first run is recognized as
  well (#1652).
- What waits on a worktree piece starts only once its work is merged, whatever state the piece was in when you accepted
  it. `ccx q done ID --ok 1`, which `ccx q ls` told you to run before the merge, let it start without those files. When
  you merge by hand after that yes, or git cannot show the merge (an edited squash, work you did yourself, files left in
  the worktree), say `ccx q done ID --ok 1` once more; when the worktree is gone, once is enough. The answer says what
  still waits (#1219).
- `ccx q accept` lands work that is only uncommitted in the piece's worktree, as after a `ccx resume`; it refused it as
  "already accepted" (#1221).
- The queue learns `ccx verify RUN --ok 1` also for a piece whose check had passed; before, it reached only unverified
  pieces. So under `ccx q run --gate` it releases what waits on a piece in the project folder (#1219).
- A write run that `--max-usd` stopped before its review or a fix round leaves its piece `unverified` until you accept
  it, also when its check passed; the queue said `done` while `ccx q accept` refused the same piece. Naming such a
  worktree piece in `ccx q accept` is that acceptance, as for any unverified piece (#1367).
- A piece that was split is no longer closed as done when one of its parts was judged wrong (#1366).
- A review that lists a `[must]` item starts its fix round for that item alone; the other problems beside it are kept as
  notes, at most three (#1437).
- Tests a reviewer wrote (`review_mode = "tests"`) count as failed when they are marked `expectedFailure`, and their
  `setUpModule` / `tearDownModule` run (#1433).
- An edit to a file behind a linked folder that was there before the run (a junction on Windows) is seen like any other
  edit of an untracked file. Only its size and time are compared, the file is never read (#1654).
- When files were written or removed while a read-only run worked, the receipt says so and names them
  (`changed_meanwhile`). It is a notice: ccx cannot tell who did it, puts nothing back and does not fail the run
  (#1228).
