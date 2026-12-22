- Antigravity as a read-only sub-agent or reviewer is now told to use its file tools and to run no command (#613). In read
  mode it is refused every command, and the refusal ends its run with an empty answer, while ccx's prompt said "your
  shell tool works": in a real run (agy 1.6.1) a review came back with nothing. Its permissions do not change, and
  Codex, Claude and Antigravity's write runs get the same text as before.
