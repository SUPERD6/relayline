- `ccx undo`: a list of untracked files in `undo.json` that cannot be used (a name that cannot be decoded, or not a
  list at all) now gets a refusal that names the run and the field and says what to do by hand, with no file touched,
  instead of a traceback or a decoding error. A string or an object in `untracked` used to be read character by
  character, and files that were there before the run were moved aside; an `after` of the wrong shape was read as "no
  end record", which also put back edits made after the run. Both are refused. The same unreadable name in a later
  run's record no longer stops the undo: only the sentence about that run changes. On Linux ccx itself writes such a
  name for a file name that is not UTF-8. The page's card says the record cannot be read. Lists `ccx undo` does not
  read are not looked at (Fixes #964, Fixes #978).
