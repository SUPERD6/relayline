- `ccx q accept`: a piece approved while its joint check runs (`ccx q done --ok 1`, `ccx verify --ok 1`) is no longer
  recorded as merged before the check has passed. When the check failed, the merge was taken back but the queue kept
  `merged`, so accepting it again said "already accepted" and pieces waiting on it could start without its code.
  Your approval is kept, and `ccx q accept` lands the piece again. An item left like this by an earlier version is not
  repaired.
