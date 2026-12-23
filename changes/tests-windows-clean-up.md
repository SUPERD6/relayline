- Tests on Windows: cleaning up a test's folder is tried again also when Windows says "the directory is not empty" for a
  moment, as it already was for a folder still in use (#1793), and the fetch time-out test knows a process by its
  number and its start, so another process with the same number is not taken for it (#1792).
