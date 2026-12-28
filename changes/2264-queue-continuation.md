- The API no longer offers `go_on` for a terminal continuation while its original queue still holds the
  older worktree copy. Questions from that continuation stay visible and read-only until the queue
  releases the piece (#2264).
