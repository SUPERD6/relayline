- Internal: handing out work and reviewing it no longer import each other. `delegate`, `review`, `review_pipeline`,
  `review_task` and `review_tests` were a group of files that all reached each other. The request itself is now in
  `ccx/request.py`; who wrote a change and whether a reviewer is independent of them in `ccx/writers.py`; the task a
  review judges against and the check of its quotes in `ccx/review_task.py`. `ccx/delegate.py` hands the review the
  function that starts an agent. Behaviour unchanged. No such group is left inside the layers (`python scripts/layers.py
  --stats`, "without the wrong-way ones"); six listed wrong-way imports still close circles between layers (#1589).
