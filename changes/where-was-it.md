### Changed
- `ccx run --carry-on` finds the folder also when a command set a variable to a fixed path and used it (`$d = 'C:\drafts'; ... "$d\a.py"`),
  which stopped a real take-over of an Antigravity conversation. Only a value given once, for certain and read the same by bash and
  PowerShell is used; everything else is still "cannot tell".
- When it cannot tell, the answer lists the one or two folders most of the work seems to have been in (the one you are in first when it
  is among them), each with the whole command to go on there (or a short one that says what to add; for `--project`, with the
  project's autonomy level, L1 at most, or L0 where that folder has it); the commands are printed on stderr too, ready to be copied.
