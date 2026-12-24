- **Experimental, off until a person sets it up: `ccx walk`, the changed page is clicked through before the review.** The
  agent that did the work leaves at most 12 steps (open, click, fill in, should see); ccx starts the page with the command
  the person set for the project, goes through the steps in a browser without a window, and keeps a picture of each step,
  what changed, page errors and failed requests. The page reaches this computer only. The reviewer reads the steps, what
  came of them, and which buttons and pages the task names that no step tried. "Not clicked through" is said, with the
  reason, and "passed" never reads as reviewed; the run's own result does not change. Needs Playwright next to ccx, which
  stays optional; `ccx walk show RUN` lists the pictures ([docs/walk.md](docs/walk.md), #1903)
