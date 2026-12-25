- Tests: two that failed now and then on slow machines (#2009, #1995). The made-up Windows of `tests/test_job_inside_lookup.py`
  takes its clock when the test starts, not when the run of tests did; the test of an error in the now card of a hook no longer
  runs into the time limit of one second first.
