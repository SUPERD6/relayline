- `ccx run --image FILE` and `ccx resume --image FILE` (repeatable) show the AI a picture: a screenshot, a drawing. Codex and Claude Code
  get the picture itself; one that cannot be given any (Gemini CLI, Antigravity, dsh, the providers) is not started, and the
  message says who can. The pictures are copied into the run's folder and stay with the job: a retry, another vendor that takes
  over, the reviewer and `ccx run --after` get them, and `ccx resume` sends only the new ones. The receipt says which went to whom.
  Tried with the real `codex` and `claude` against a stand-in for their services, not yet with a real model (#2178).
