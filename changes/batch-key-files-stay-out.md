- When ccx commits a piece's work, new files named like keys or password files (`.env`, `*.pem`, `credentials.json`
  and the like) stay out of the commit: they stay in the worktree and the answer names them in `left_out`.
- When a queue piece or a lane's piece could not be committed, the answer says why in `not_committed`.
