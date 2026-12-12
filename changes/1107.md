- Fixed: a line of sub-agent output that is valid JSON but not an object (`[]`, `3`, `null`, `"x"`, `true`) no longer
  fails the whole run. The first-session-id check on the running child's stdout and the whole-output fallback of the
  Claude parser used to call `.get` on it and raise `AttributeError`; such a line now counts as "not an event" and is
  skipped (#1099). The Codex, DeepSeek and Gemini parsers only read lines starting with `{` and were not affected.
