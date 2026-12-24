- Experimental: the time limits of sub-agents and checks, and stall detection, no longer run while the computer sleeps; the
  record says how long it slept (`slept`).
- Experimental: when an attempt lost its connection and no AI tool's service can be reached, the run stops (kind `env`) and
  keeps its work instead of going on with another tool that would fail the same way (`run.offline_stop`, on as shipped).
- Experimental: no run starts while less than 100 MB is free where ccx's folder, the project or the temp folder is; the
  refusal says how much is missing (`run.min_free_mb`, 0 = do not look). A check that failed while the project's or the
  temp folder's disk was full is no verdict on the work, as it already was for ccx's own disk.
