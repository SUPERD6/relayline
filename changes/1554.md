- The shared and project memory, the board and the learned routing/split state are written under OS locks the system
  releases when their holder dies (`memory.os.lock`, `.ccx/board.os.lock`, `<state file>.os.lock`), no longer under
  files that every waiter deleted after 10 s, which let two writers in at once and left `memory.lock` behind when the
  start hook was cut off at its time limit (every later start then waited 10 s and timed out). A command waits up to
  10 s as before, then stops with an error and writes nothing; a session hook (`ccx mem delta`, `ccx turn`) waits at
  most 0.5 s (and never past half its remaining time), skips that step with one stderr line and a `ccx doctor`
  hook-error line, and shows the skipped notes or messages at a later start or turn. The old file names are left to
  older ccx versions, so the two never delete each other's lock. The task-routing script carries the same lock (#1526).
