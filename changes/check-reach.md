- Experimental, off as shipped: `check.sensitivity = "reach"`. After a `--check` that passed, ccx runs it again in a copy
  of the folder with the run's change taken out (new tests stay). `check.reached` says `yes`, `no` or `unknown`, and
  `check.reached_why` how that is known; a check that passes without the change too counts as weak evidence. No model is
  asked; the check runs once or twice more. `ccx_show` says `check_reached`, and its `part: check` now begins with the
  command and its exit code. `off`, `warn` and `escalate` do what they did.
- A project's `REVIEW.md` goes to every ccx reviewer that reads the change, as the last commit before the work began has it. It can ask for more, not for less. When the file in the folder is another one, the review's `notes` say so.
