- Tests only: `tests/test_stop_goes_on_2037.py` no longer gives a slow machine half a second to list all programs, or a program
  half a second to note that it was asked to end (#2072), and does not ask `ccx stop` to be the one that ended the agent.
- `scripts/compare_ways.py`: on Windows only what began after its parent did counts as a process of the measured run. A number
  that another process had before made it count half of the system once (#2071). It only counts, it never ended any.
