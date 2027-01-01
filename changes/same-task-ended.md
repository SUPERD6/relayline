- Fixed: the same task given twice at once, when the first run ended at the moment the second command gave up waiting for
  it: the second one waited three more seconds and said "run (just starting) is doing this same task right now", without
  a run id. It now says that run X did it and ended just now, with that id (#2365).
