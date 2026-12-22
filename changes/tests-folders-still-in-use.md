- `scripts/compare_ways.py`: its temporary folder is removed also when a process that was just ended still holds it for a
  moment (Windows), and named if it cannot be removed (#1721).
- Tests: a test's hub is removed only after the `ccx run --bg` processes that ran a sub-agent and whose record has ended
  are gone: a file written in between failed the test with "Directory not empty" (#1718).
- Tests: `test_takeover.py` checks what the takeover notice says without its half-second limit, which a busy machine
  could pass (#1737). The limit itself is unchanged.
- `scripts/compare_ways.py`: a process that ended after a stop is no longer now and then reported as left running (#1743).
