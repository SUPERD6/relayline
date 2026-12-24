- `ccx run` with a task that already ran and ended within the last hour says so in one line on stderr, with that
  run's id and how it ended, and does not hold the new one back for it (#1836). Of one that was cut off it says so,
  with the `ccx resume` that goes on with it, and of one whose AI still runs without its ccx it says that; a fix
  round's end counts as its end. `--again` says nothing.
