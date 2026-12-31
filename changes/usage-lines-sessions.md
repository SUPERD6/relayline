- Usage: the reader behind `ccx report`, `ccx stats` and the caps on Codex sub-agents no longer cuts a line of a plain session
  file (Codex or Claude Code) in two, and loses it, when its text holds a raw U+2028, U+2029 or U+0085; it counts as in a
  compressed copy. The check whether a person is working in a Codex conversation reads such a line too (#2307).
- Usage: when one Codex session file holds a second session, each keeps its own usage, parent and unreadable part. The
  children of the second one's parent were not found, and a request cut short before its header was charged to it. Its
  running total may go on from the first one's or begin at zero. Where its first total may include usage that could not
  be read before it, that part is said to be unknown.
  Looking up a parent's children reads an unrelated file once in a process, then only what was added to it (#2327).
