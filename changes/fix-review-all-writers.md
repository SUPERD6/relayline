- When a run changed hands between vendors, an independent review now excludes every vendor whose work is in the
  reviewed change, not only the last one, in the plain, confirming and test reviews and across fix rounds. With nobody
  else available the review is recorded as `independent: false`. A vendor that left nothing behind can still review.
  What cannot be told counts as written. When the records of a continued run do not show every writer, the review still
  runs and is recorded as `independent: false` with the reason (a test review: `unknown`).
