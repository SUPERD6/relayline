- tests: `test_known_live_writer_in_same_workspace_blocks` no longer hard-codes pid 1234, which can equal the pytest
  process's own pid and is then skipped as "self" by `known_writers` (most likely the cause of the macOS 3.11 flake on
  main `267595a4`: reproduced by stubbing `os.getpid` to 1234, but the CI log did not print the real pid); it uses
  `os.getpid() + 1`. A new `test_known_writers_skips_this_process_itself` pins the skip-self behaviour for both the
  `pid` and `ccx_pid` fields. Tests only, no product change (#944).
