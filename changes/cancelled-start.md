- Fixed: a `ccx_run` that its client cancelled while the job was still starting could leave the job in the MCP table, so
  the same `request_id` was answered with "already started" for a job that had been stopped; the server now looks until it
  has ended and takes it off. `ccx_show` without an id lists a stopped job as `stopped`, not as `stale` (#1731).
