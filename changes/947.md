- `ccx q add --plan` now warns when a plan task names `cwd`, `tier`, `model`, `effort` or `review`: the queue does not keep
  them (it routes each piece itself and runs it in the project folder), and the warning lists which task named which
  field, in the existing `warnings` of the output. A plan without these fields prints exactly what it printed before.
  The `ccx batch` `deps_ignored` hint and the docs now say the same, so following "use `ccx q add --plan`" no longer
  drops these fields silently. The queue itself still keeps nothing new (#941).
