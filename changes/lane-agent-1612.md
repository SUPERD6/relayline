- **`ccx q run --lanes` no longer sends one vendor's model to the other's program** (#1612). Pieces added without `--to`
  share a lane; when routing gives the next one to another agent than the lane's session, it now starts its own session
  there (`warm: false`) and the lane goes on from that one. Before, it went into the old session with the other vendor's
  model name (`codex:opus`). `ccx batch --lanes` was not affected. Tested with fake CLIs only.
