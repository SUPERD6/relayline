- `ccx q run` and `ccx q accept` judge a weak check alike: one function answers whether a queued piece has evidence, so
  a piece whose check does not count for `q accept` is `unverified` for `q run` too. `ccx q ls` says why and how to
  release it, a piece that waits on an unverified one says so, and `ccx q accept --all-ready` names the unverified
  pieces it leaves out (`left_unverified`). Other weak checks count as before (#774).
