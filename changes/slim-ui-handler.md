- Internal: what the server of `ccx ui` answers is a class of its own now, not one written inside `UI.__init__` (538 lines, now 52);
  behaviour unchanged. A new limit in `tests/test_layers.py` that may only go down: the lines past 300 in any function but
  `delegate.run`, which has a limit of its own.
