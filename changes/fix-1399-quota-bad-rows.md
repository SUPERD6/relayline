- Quota readings: a record of the wrong shape is skipped and counted instead of failing the whole read, and
  `quota.pressure` reports per source whether it was `ok`, `empty` or `unreadable`, with its bad lines (#1399).
