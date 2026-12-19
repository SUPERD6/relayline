- `ccx undo --apply` now refuses, with exit code 2, when git cannot list the files the run added or the untracked
  files, as the overview page already did: nothing is put back, moved or recorded from an incomplete list (#1390).
