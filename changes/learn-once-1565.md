- What a run teaches routing is now written once, for the whole run. When the installed task-routing skill failed on a later
  attempt, the earlier ones had already been learned, and learning the run again counted them twice. When that
  skill or its price table is broken ccx now says so, and nothing it should have learned is lost: a verdict you give is
  written and learned by a later `ccx verify --sweep`, runs that wait for a probable verdict go on waiting, and a failed
  run is learned when you judge it. `ccx verify --builtin` writes nothing then: give it again (#1565, #1777).
- A price that is not a finite number (`NaN`, `Infinity`) counts as no price instead of ending up in the run's cost (#1777).
