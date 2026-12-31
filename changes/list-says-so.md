- `ccx q ls` and `ccx q accept` say `not reviewed: ...` for a piece whose review was due but could not be made, such as
  when every reviewer was at its usage limit. Before, it looked like any other finished piece. It can still be accepted.
- `ccx q nod` says at once (`first_change`) when no AI may change files in the project yet, with the line for the person
  to type. Before, the list began in the background and stopped there.
