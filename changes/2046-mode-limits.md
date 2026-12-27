- With no explicit `--mode`, a status update such as “Fix looks good, don't touch the tests” stays read-only.
  A direct request to add pagination to the list view can still ask for an edit while sparing the tests or
  everything else. This covers English and Chinese wording (#2046). Explicit modes and the default are unchanged.
