- With `[review] mode = "tests"` (off by default), the folder the reviewer works in no longer has the files that by their
  name or folder may hold a key or a password. The reviewer is told which ones are missing, so that a test that fails only
  for want of one is not taken for a fault; the run's record names them (`left_out`), and so does the reason of an Unknown.
