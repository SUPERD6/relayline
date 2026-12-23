- task-split: when the file with what it learned (`split-state.json`) is damaged (cut off, not UTF-8, a field of
  another kind), recording an outcome keeps it as `split-state.json.bad-<time>` and says so, where before what had been
  learned was silently written over; `show`, `size` and `check` say when they fall back to the defaults (#1684, #1548).
