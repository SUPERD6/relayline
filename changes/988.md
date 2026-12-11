- `ccx ui` no longer says "Undone" when an undo left things behind in two more cases (#969): a file that was not put
  back because its copy failed, and a new file of the run that was added to git after the run ended. `undone.json`
  records them as `not_restored` and `new_left`, and the card shows "Partly undone" with the names. Which files
  `ccx undo` touches is unchanged; records written before this keep showing as they did.
