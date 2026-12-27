- With no explicit `--mode`, a status update such as “Fix looks good, don't touch the tests” stays read-only.
  A direct request to add pagination to the list view can still ask for an edit while sparing the tests or
  everything else. A combined limit such as “don't touch tests or edit any files” keeps it read-only.
  This covers English and Chinese wording (#2046). Explicit modes and the default are unchanged.
