### Changed

- **Handing out work and reviewing it no longer import each other** (#1589, step 9j). `delegate`, `review`, `review_pipeline`,
  `review_task` and `review_tests` were the last group of files that all reached each other. The request itself is now in
  `ccx/request.py`, who wrote a change and whether a reviewer is independent of them in `ccx/writers.py`, the task a review
  judges against and the check of its quotes in `ccx/review_task.py`; `ccx/delegate.py` hands the review the function that
  starts an agent. Nothing ccx does or prints changes. With this no group is left (`python scripts/layers.py --stats`).
