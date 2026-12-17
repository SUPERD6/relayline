- `ccx q accept` cut off after its merge and before its records (killed, window closed, power gone) no longer has the
  next accept build on that unchecked merge (#1229). Right before each merge it notes the piece and where the branch
  was, next to its merge lock; the note goes once the outcome is recorded. The next accept into that project that
  finds it, with the merge still in the branch and not recorded, stops (`unfinished`, exit 2) and changes nothing; its
  `next` gives both ways on: run `ccx q accept` of that piece again, which checks the merge as it is and takes it back
  when the check fails, or take it back with the git lines given; deleting the named record lets accepts through. A
  record that no longer matches is dropped with `unfinished_cleared`. Without a cut-off accept the output is unchanged.
- `ccx undo <id> --apply` of a run in a project now holds that project's merge lock (#1234): while a `ccx q accept` or
  `ccx autonomy merge --apply` runs there it is refused at once (`busy`, `refused`, exit 2) and changes nothing, so a
  joint check no longer passes on a tree the undo changed under it. `ccx undo` without `--apply` is not held.
