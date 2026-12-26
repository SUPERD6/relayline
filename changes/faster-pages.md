- The home page of `ccx ui` and `ccx now` do less for the same answer (#1379): the runs of a piece, a project folder and
  a queue's titles are looked up once per page, looking for changed runs every 5 seconds reads only what was added to
  the ledger, and `ccx now` no longer loads what only stopping and queueing need. What they show is unchanged.
