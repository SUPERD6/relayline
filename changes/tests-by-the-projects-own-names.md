- An old test that gets a new name is flagged as an edited test also when only the project's own rules say that it is not run any more: pytest's `python_files`, the file
  patterns, `-k`, `--ignore` or `--deselect` of the check, or the settings of a JavaScript test runner that say which files are tests. What a check ran is listed by the
  same `python_files`.
