- `ccx ui --changes --seen` leaves a valid personal record untouched when no unread rows remain and the offset
  is positive. It returns `marked: false` and points back to `--offset 0` (#1461).
