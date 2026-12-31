- `ccx q run`: a piece that is the only one left to write no longer works in the project folder while other finished
  pieces wait in copies of their own; it gets a copy too. Before (most often after a cut in the middle of a list), what
  it changed in files that git tracks made `ccx q accept --all-ready` refuse all the others ("uncommitted changes"). A
  piece that waits for that last one now starts once it is accepted, as after any piece with a copy of its own, also in
  a list that was not cut.
