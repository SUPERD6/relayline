- When a start of `ccx_run` is given up (cancelled or turned down) just as the same `request_id` is sent again, the second call now
  starts the job. Before, it could answer `no job ... in this project`, or show a job that never was as failed; `ccx_show` could too, while
  it waited for that job. No job was left behind (#2365).
