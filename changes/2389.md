- Tests: clearing up after a test waits until a `--bg` run that was refused or not delegated has written its last file
  (`wake.json`), so that its notice for the lead no longer lands in a folder that is being removed ("Directory not
  empty", #2365).
