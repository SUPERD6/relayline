- An old test that gets a new name is flagged as an edited test also when only the project's own rules say that it is not run any more: pytest's `python_files`, the file
  patterns, `-k`, `--ignore` or `--deselect` of the check, or the settings of a JavaScript test runner that say which files are tests. What a check ran is listed by the
  same `python_files`. For a JavaScript runner (jest, vitest, mocha, playwright, cypress and the like) the command, the script of `package.json` that it runs and the patterns in the
  runner's settings are read (`testMatch`, `testRegex`, `include`, `spec`, and those that leave files out); patterns that the settings work out in code are not known, and
  then every new name is flagged. One that is deleted, or moved without git, is flagged as well. A file that only the project's rules make a test is not yet flagged when its content is edited.
