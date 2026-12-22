- What an installed task-routing copy accepts is read from its function signatures, no longer guessed from a
  `TypeError`. A bug inside the skill used to be taken for an older copy: ccx called it again without quota, risk and
  kind of work and used that pick without a word. Now the function is called once and the error names the skill file
  and line. A run already going still takes its quota fallback by tier (`route.fallback.routing_error`), and the
  reviewer list goes on; both say so on stderr (#1565).
- With an older installed copy routing works as before, and the answer has `not_considered`: what the copy could not
  take, and the command that links the current one. Shown by `ccx route`, `propose`, `run`, `batch` and `q run`
  (#1565).
