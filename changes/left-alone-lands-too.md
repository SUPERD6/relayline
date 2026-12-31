- `ccx q run`: a piece that is the only one left to write no longer works in the project folder while other finished
  pieces wait in copies of their own; it gets a copy too. Before, after a cut in the middle of a list, what the last
  piece wrote there made `ccx q accept --all-ready` refuse all the others ("uncommitted changes"). A piece that waits
  for that last one starts once it is accepted, as it does after any piece with a copy of its own.
