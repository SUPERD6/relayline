- Quota readings: a record of the wrong shape is skipped and counted instead of failing the whole read, and one session
  file that cannot be read no longer hides the others. `quota.pressure` and `ccx quota` report per agent whether its
  records were `ok`, `partial`, `empty` or `unreadable`, with the bad lines; the quota line of `ccx doctor` says when
  readings could not be read (#1399).
