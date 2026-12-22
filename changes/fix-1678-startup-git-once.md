- `ccx mem delta` (the session-start hook) asks git about its folder once instead of up to four times (#1678).
  One `git rev-parse --git-common-dir --show-toplevel` answers both questions; the project root, the relay hint and
  the task-checkpoint lines take their answer from it (find_root used to run twice with the same result).
  `CHECKPOINT_ROOT` still comes first for the task lines. Same output; inside a `.git` folder the common dir still
  counts, as before.
