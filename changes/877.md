- Speed: the per-turn hook (`ccx turn`) no longer re-reads whole session files. The long-conversation hint and the
  "what the other tools did" lines read only what was appended since the last turn (state in the hub's
  `context-turns.json` and in the `.ccx/seen/` cursor, each with a file fingerprint; a cut, replaced or unreadable file
  is read whole, as before), a first look reads only the last half hour of a big file, and a turn that runs out of
  time keeps what it read, so the next one carries on instead of starting over. Notices of finished background runs
  are taken first and still shown after the other tools' lines, so a slow step no longer makes a turn lose them.
  Codex sessions not written in the last two hours are not even opened. Output is byte-identical; known differences
  (an in-place edit in the middle of a file, events written out of time order) are in the PR (#842).
