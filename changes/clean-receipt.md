- Added: a receipt names the files that changed and that the agent did not say it changed: `changed_not_said`, and "also changed, not
  in the agent's list: b.py" in the recap. Until now only the count in `diffstat` gave it away, also when the task had
  said to touch no other file. `ok` and the label stay as they were.
- Added: `ccx now` says why a piece of work did not get done (`why: heron.cfg is missing`; `why` in `--json`), so it need
  not be opened to find out.
- Changed: a line of `ccx now` says only what a person can use ("check passed, no review") instead of "execution finished,
  delivery done, check missing, review missing, decision pending, version unknown" on each. `--json` keeps every fact.
- Changed: a receipt no longer carries `route.learns`, which was about routing and not about the run. The one-line receipt also
  leaves out `git_pending` when nothing is pending, and `requested_agent` and `requested_model` when they are who did it, as
  the whole one did already. `output.lead full` and `ccx show --full` are as before.
