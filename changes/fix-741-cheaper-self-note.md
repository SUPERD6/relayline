- README: the "doing it yourself is cheaper" stderr note is now described as it behaves. It appears only when a person at
  a terminal (no Claude Code or Codex session detected) names `--to` and the task scores as very small; a larger task
  gets no note, and a lead's call (an agent's subprocess counts) is refused as `delegated: false` in the stdout JSON
  with nothing on stderr. No code change; tests pin the three cases (#741).
