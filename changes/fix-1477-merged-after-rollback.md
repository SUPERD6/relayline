- `ccx q accept`: a piece approved while its joint check runs (`ccx q done --ok 1`, `ccx verify --ok 1`) is no longer
  recorded as merged before the check has passed. When the check failed, the merge was taken back but the queue kept
  `merged`, so accepting it again said "already accepted" and pieces waiting on it could start without its code.
  Your approval is kept, and `ccx q accept` lands the piece again. `ccx q done` and `ccx verify` say so when a running
  merge kept them from recording one; for a branch you merged by hand, give the verdict again afterwards. A piece whose
  own check had passed still releases what waits on it with your verdict alone, now with that warning. An item left
  wrong by an earlier version is not repaired.
