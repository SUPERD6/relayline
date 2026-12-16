- Antigravity CLI (`agy`) can take work as a sub-agent: `ccx run --to antigravity --model <slug from agy models>`
  (#609). **Experimental**: written from Google's pages and tested with a stand-in, never run with a real `agy` (#613).
  Read runs pass `--mode plan --sandbox` (plan is not a read-only guarantee), write runs `--mode auto`, which also
  edits other git repositories outside the task's folder; `[permissions.antigravity]` changes both. No model is built
  in, so without your own tier rows it is never picked on its own; nothing changes when `agy` is not installed.
