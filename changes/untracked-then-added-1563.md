- Review: a file that git did not track before the run, which the run changed and then added to git (`git add` or a commit), no longer
  passes for a new file. A changed test among them is named as an edited test, the undefined-name check does not blame the run
  for the old code in it, and the clean-run skip (off by default) does not apply. One that the run only added is no longer
  taken for a test that the run wrote (#1563).
- A named pipe that a run leaves in a file's place is not opened any more: `ccx run` waited for ever, in the undefined-name
  check for a file git did not track, and in what the check covers for a `conftest.py`, a `package.json` or the settings of
  pytest and the JavaScript test runners. Linux and macOS only (#1695).
