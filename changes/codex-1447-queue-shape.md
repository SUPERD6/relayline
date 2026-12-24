- Report the queue line number without showing the record or a traceback for non-object JSON and records
  that exceed Python's integer or nesting limits. Lists and read-before-write operations stop at that line (#1447).
