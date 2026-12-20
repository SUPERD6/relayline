- CI: Give each main commit its own hygiene group so a later push cannot replace a pending check (#1470).
  Pull requests and other branches still cancel older runs on the same ref.
