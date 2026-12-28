- The shared API can list jobs, show their details and preview an in-place undo without loading either web page
  module. The API and the pages still use the same run filters and checks on what the undo would touch (#2234).
- API, page and grant previews stop if an earlier file swap needs attention. In a terminal,
  `ccx undo RUN` can still put a missing file back before listing what an undo would change.
- Previewing an undo of staged changes no longer creates a Git blob for the proposed result.
