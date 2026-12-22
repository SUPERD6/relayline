- Tests: `test_mcp_jobs` waits for the process of a finished job to be gone before it removes its folder; one run in CI failed on
  the folder still being written to (#1716). ccx itself is unchanged.
