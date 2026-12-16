- Antigravity CLI (`agy`) can take work as a sub-agent: `ccx run --to antigravity --model <slug from agy models>`
  (#609). **Experimental**: written from Google's pages and tested with a stand-in, never run with a real `agy` (#613).
  Read runs pass `--mode plan --sandbox` (plan is not a read-only guarantee), write runs `--mode auto`, which also
  edits other git repositories outside the task's folder, which ccx cannot see or undo;
  `[permissions.antigravity]` changes both. No model is built in. Known limits (#1199): an `antigravity` command on
  PATH counts as installed, and without tier rows `ccx way`, the `other` role and `ccx selftest` can still pick it
  and then fail for lack of a model.
