- **What a request costs is its own price in more places.** Haiku 5.5 takes five times the price for a request over
  100,000 tokens, and a cache kept for an hour costs 2x to write (five minutes: 1.25x). `ccx lead` (`--breakdown`,
  `--suggest`, `--cache`, `--hint`), `ccx ab done`, `ccx verify --builtin --agent-id`, the helpers on the token page,
  the "do it yourself" estimate of `ccx route` and "one model rung down" in `ccx report` now count both. A model
  without a known price is shown as unknown (`null`), not as $0; `ccx report` says "+ unknown" next to a total that
  leaves out such requests of the lead or its helpers (`requests_cost_open`).
- **`ccx lead --suggest` reads what a reply used in the end.** Claude Code writes a reply as several lines and the
  first one has only the start of its output; the last one is taken now. `ccx lead --cache` no longer takes a Codex
  line that is written twice for a second break.
- **`ccx trial`: a turn of the lead counts for one task.** With two tasks open at once, the turns in both times were
  counted twice; they count for the one the lead began last. A self-run or a tagged conversation in whose time
  another task was begun, or a self-run of which no turn was found, is left out of the comparison and says why. So is
  every self-run and `ccx trial tag` row of an older ccx (it took one price for all requests), and a delegated task when
  a later task may have some of its turns and does not say its conversation (`ccx ask`, `ccx batch` and a list's pieces
  do not). A `ccx discuss` is no task here: the turns in its time count for the task before it.
  `ccx report` leaves out the same self-runs.
- **A self-run sample (`defaults.ab_self_rate`) counts its own conversation only**, as one of `ccx trial` did; the
  turns of other conversations open at the time were in it too.
- **A Codex helper keeps its own use** when the total it inherited is written once more before its first answer (its
  real use read as nothing), or when its first own total is above the inherited one (only the difference was counted).
- **`ccx way --stats`: a piece another agent carried on is one piece**, as in the costs, not two; an answer to a board
  message is no follow-up of the piece.
