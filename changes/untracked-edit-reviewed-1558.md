- A run that only changes or deletes a file git did not track yet is no longer taken for one without changes: the
  change line counts it and the review is given the file as it is now (its earlier text is not known) (#1558).
- A review that was asked for (`--review on`, or a task marked `visible` or `critical`) and finds no change to look at
  is recorded as `not-run` with the reason instead of being left out without a word (#1558).
  Such a run is now reported as `PARTIAL` where it could say `DONE`; its exit code stays the same.
