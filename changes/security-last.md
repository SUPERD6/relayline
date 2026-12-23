- Windows: a `--check` no longer finds a program file that came in during the run and is named like a program on PATH;
  it runs with the one on PATH, and so does what it starts. The receipt lists such files (`programs_passed_over`).
  Scripts the project already had (`gradlew build`) run as before. **On by default**;
  `ccx config set check.skip_new_programs false` goes back to a label only. A passed check with this field or
  `program_from_task_dir` is now weak evidence: headline `UNVERIFIED` until a review by another vendor passed, a review
  is asked for in `[review] mode = auto`, and the automatic merge leaves it to the person. `program_from_task_dir` now
  also sees programs after `&&`, `call`, `cd sub &&` and `cmd /c`; `ccx q accept` and `ccx relay` compare with where the
  work began (#774, #800, #801). `ccx q accept` does not take a pass with `program_from_task_dir` as evidence by itself.
- A background run whose hub is in the system's temporary folder (a test's or a trial's) no longer writes its "finished"
  line into the Claude Code conversation it was started from; the line stays in that hub for its own next turn (#829).
- **Changed:** an agent is a provider when its name is in `[providers.*]`, whether or not it has an `env` table; one rule
  for how it is started, what it is given and how cost and limits are booked (#954). Who is affected: only a provider
  you added yourself that has no `env` table, or is on the `codex` CLI without choosing a `model_provider` in `args`
  (every one ccx ships has both). One that names no server and key in `args` either is refused before it starts, with what
  to do: put them in its table, or use `--to claude` / `--to codex`; `ccx agents` and `--to auto` no longer count it as
  ready.
  On the `claude` CLI such a provider now needs its key from its `--settings` file, and on `codex` it runs without apps,
  plugins and Codex's own sub-agents, as every other provider does.
- The message about a missing provider key also names `security.env_pass`, for a lead started by `ccx relay continue`.
