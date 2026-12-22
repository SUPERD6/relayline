- Antigravity CLI (`agy`) can take work as a sub-agent: `ccx run --to antigravity --model <slug from agy models>`
  (#609). **Experimental**: written from Google's pages and tested with a stand-in; what has been run
  with a real `agy` since is in [docs/acp.md](docs/acp.md) (#613).
  Read runs pass `--mode plan --sandbox` (plan is not a read-only guarantee), write runs `--mode auto`, which also
  edits other git repositories outside the task's folder, which ccx cannot see or undo;
  `[permissions.antigravity]` changes both. No model is built in: ccx does not pick it on its own until your tiers
  table gives it one, and only the program `agy` is looked for (adapter fields `command` and `needs_tier_model`).
