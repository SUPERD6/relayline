- A receipt whose check failed (`check_failed`, `check_baseline_failed`) now has `ok: false`; it said `ok: true` beside
  the headline `CHECK_FAILED`. `ccx show`, the rows of `ccx batch` and the page's data say the same. The exit code (0),
  the stored `run.json`, the ledger and the words of the recap line stay as they were.
