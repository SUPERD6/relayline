- `ccx q add` refuses a dependency on the new piece's parent or any ancestor before writing to the queue.
  `--parent 1` now names q1 just like `--dep 1` (#2152). Repeating an add without a request ID also finds a
  pending piece whose parent an older version saved as `1`, unless `--again` is given (#2173).
