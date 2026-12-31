- `ccx_run` sent again with the same `request_id` in the moment the start before it is given up (cancelled, or turned down) starts the
  job. Before, it could answer `no job ... in this project`, or show a job that never was as failed; no job was left behind (#2365).
