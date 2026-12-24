- Memory suggestions, the intake state and the DeepSeek Harness archive queue no longer treat a file that cannot be
  read or holds broken JSON as empty: the command now fails with the file's name and the original stays untouched,
  so its records are still there once it is readable again. Writes to the suggestions file and the archive queue
  go through an atomic replace (#1391).
