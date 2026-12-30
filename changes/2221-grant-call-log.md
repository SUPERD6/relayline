- Grant CLI tests now retry reading the fake call log when a background writer briefly locks it on Windows.
  Persistent read errors still fail the test (#2221).
