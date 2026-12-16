- `ccx namecheck` and write runs no longer drop a changed `.py` file in silence (#1188): a file that cannot be read,
  one that is gone before it is read, and a changed file git shows no lines for (e.g. rewritten as UTF-16) are listed
  in `not_checked` with why. A list cut at 10 now says how many there are (`not_checked_total`). A run's receipt, the
  one-line one and its `recap` included, carries `namecheck_not_checked` when a changed file was not checked (by
  design skips such as a star import too). Exit codes are unchanged.
- `ccx namecheck --json` prints the JSON and nothing else (the hit lines no longer precede it; they are in `hits`),
  also for a file name that cannot be written as UTF-8 (#1188).
