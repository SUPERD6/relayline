- Internal: five more parts of the run loop (`delegate.run`: what the command line says about sub-agents of its own, what keeps a
  read-only Claude run from writing, the hand-over between vendors, reading back what a stopped attempt spent, its usage and price)
  are functions of their own; `run` went from 1498 to 1313 lines and its limit from 1515 to 1330. Only moved, behaviour unchanged.
