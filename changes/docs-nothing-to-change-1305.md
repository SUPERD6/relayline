- `ccx way --preset` with `--check`: a docs stage that had nothing to change is shown as `NOTHING_TO_CHANGE`, no
  longer as `FAILED`, also after `ccx resume`; a docs stage whose check failed once no longer stays
  `CHECK_FAILED` when the check passes on `ccx resume` (#1305).
