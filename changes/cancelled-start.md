- Fixed: a `ccx_run` that its client cancelled while the job was still starting could leave the job in the MCP table for
  good, so the same `request_id` was answered with "already started" for a job that had been stopped. Now it starts a new
  job once that one has stopped (and says so until then); a job that had ended before the stop is kept. `ccx_show`
  without an id lists a job that has ended as `stopped`, `interrupted` or `finished`, not as `stale` (#1731).
