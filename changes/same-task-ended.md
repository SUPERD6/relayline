- Fixed: the same task given twice at once, when the first run ended at the moment the second command gave up waiting for
  it: the second one waited three more seconds and said "run (just starting) is doing this same task right now", without
  a run id. It now says that run X had it and ended just now, with that id and `state: finished`; the MCP tools and the
  page say so too. When that first one was turned down before it did anything and left no record, the second one does the task (#2365).
