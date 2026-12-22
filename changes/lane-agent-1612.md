- **`ccx q run --lanes`: a piece goes on in the lane's session only when it was routed to the same agent** (#1612). Pieces added without `--to`
  share a lane; when routing gives the next one to another agent than the lane's session, it now starts its own session
  there (`warm: false`) and the lane goes on from that one. Before, it went into the old session with the other vendor's
  model name (`codex:opus`). `ccx batch --lanes` routes before it makes its lanes, so routing alone does not do this
  there; after a fallback to another agent it still can (#1666). Tested with fake CLIs only.
