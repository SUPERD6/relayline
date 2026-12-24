- Tests: `tests/test_undo_shared_dir_833.py` waits until the agent has written its file instead of 2.5 seconds, so it no
  longer fails on a machine where ccx takes longer to start (#1936).
