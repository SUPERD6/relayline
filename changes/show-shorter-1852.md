- `ccx show <id>` and the whole result of `ccx run` leave out what is empty, what only repeats another field and how the
  model was picked (#1852): a small job went from 2,400 characters to about 1,050. A failed or missing check, a missing review,
  something pending in git and every hint stay. `ccx show <id> --full` prints the record as before, and
  `ccx config set output.lead full` leaves nothing out.
