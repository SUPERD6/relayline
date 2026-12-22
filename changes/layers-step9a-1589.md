- Internal: five circles between modules of one layer are gone, behaviour unchanged: what a handoff file looks like (name,
  order, first line, list items) moved from `project` to the new `ccx/handoff_files.py`, the shape check of
  `security.allowed_models` from `allowlist` to `rungs`, `say_skipped` from `logfile` to `hooktimeout`; `projects` and
  `semantic_cli` import small functions from the bottom layer directly (#1589).
