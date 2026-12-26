- `ccx report --publish` commits and pushes its two files and nothing else. When other files are staged in that
  repository, or commits other than usage reports are not pushed yet, it stops and says so. It asks GitHub whether the
  repository is private and does not publish to one that is not (another host cannot be asked: the answer says so), it
  publishes the page `--out` named, and a report that could not be pushed goes with the next one.
