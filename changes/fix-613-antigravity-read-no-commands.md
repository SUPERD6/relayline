- Antigravity as a read-only sub-agent or reviewer is now told to use its file tools and to run no command (#613). In read
  mode it is refused every command, and the refusal ends its run with an empty answer, while ccx's prompt said "your
  shell tool works" and "run the relevant tests": in a real run (agy 1.6.1) a review came back with nothing. The text is
  chosen for each attempt, so a run that changes agent, either way, gets the one for the CLI it is on. Permissions do not
  change; Codex, Claude and Antigravity's write runs get the same text as before.
