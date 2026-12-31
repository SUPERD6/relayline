- A job that only read and stopped because files have to change can now be answered where it is shown (`ccx ui --chat`, and the
  call `answer`): "Let it change the files" or "Not needed", also when the job had changed files before. Words alone still let
  nobody change files, and an AI is offered neither. In `ccx ui`, "Let it edit" goes on with the same job, so the request leaves
  the list (#2336); it also works there with `ui.agent_friendly` on, where the person is checked first.
- Going on with a job whose last round was refused before its AI began works (`go_on`, and the page), and is treated like going on
  after the round before: neither words nor "go on" alone let a job write that had stopped to ask; the request is shown again.
  A write round that was refused no longer counts as one in which the job wrote (#2334).
- A piece of a list (`ccx q`) that stopped with `needs_write` is finished by your yes (`ccx verify RUN --ok 1`, or Accept on the page) to
  the run that was then let change files, and what waits for it goes on. `ccx q ls`, `ccx show` and the page say so. Until then, or when
  that run failed or was judged wrong, the piece waits as before. `ccx ui` shows that run in place of a second "Let it edit" (#2335).
- What a killed ccx left half written among the older copies of a list (`state/queues/old` and `set-aside`) is cleared too (#2337).
