- `ccx verify --list` now says how many matching unjudged runs the age window hid: the JSON adds `older`, `oldest` and a
  `note` pointing at `--days 0`. The default window and the list are unchanged, and the output is byte-for-byte the same
  when nothing is hidden. The session-start line and `ccx ui` count are unchanged on purpose (#840).
