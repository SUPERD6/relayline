- `ccx archive`, and the archiving ccx does by itself, no longer put away a session that may be in use (#1634). A run
  that is at work while its record cannot be read (locked by another program, damaged, in a folder closed to this user)
  was passed over, and the session it works in could be archived. Now nothing is archived while such a run may be at
  work, by the rule `ccx undo` has (a heartbeat, or the locked record itself, changed within the last 10 minutes); the
  output names the run, and the next archiving takes the sessions. A finished run whose own record cannot be read is
  named and left alone; before, it ended the whole command with an error.
- `ccx repair` (#1640): it also names a run whose folder is closed to this user. `--apply` says that it cannot tell, not
  "nothing to fix", when a record is locked, and "nothing to fix in the records that can be read" when one is damaged. It
  counts the unreadable ledger lines also when a locked record stops it.
