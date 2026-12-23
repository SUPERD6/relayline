- CI: main has one full test run at a time. A run that has started is never cancelled; of the merges waiting behind it
  only the newest keeps its run. What a pull request runs is unchanged, and so is the personal-data check on every
  merge. CONTRIBUTING says how to find the merge behind a red run and how to get a full run of one chosen commit.
