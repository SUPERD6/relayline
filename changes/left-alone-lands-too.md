- `ccx q run`: a piece that is the only one left to write no longer works in the project folder while other finished
  pieces wait in copies of their own; in a clean git checkout it gets a copy too. Before (most often after a cut in the
  middle of a list), what it changed in files that git tracks made `ccx q accept --all-ready` refuse all the others
  ("uncommitted changes"). Where another piece could then not go on until an accept, it works in the folder as before.
