- Try two scripted workers with real Git worktrees and a joint check. Run `python -I -S -B scripts/demo/joint_check.py`
  in a trusted source checkout, or use `scripts/demo/try-joint-check.cmd` on Windows. Watch the second change roll back,
  reopen the queue and verify the repair without connecting an account (#1479).
