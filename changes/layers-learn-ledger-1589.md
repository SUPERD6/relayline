- Internal: `ccx repair` moved from `ccx/ledger.py` to its own `ccx/ledger_repair.py` (putting the rows
  into the file stays with the ledger), and the one rule for "this
  attempt's cost is unknown" from `ccx/learn.py` to `ccx/metering.py` with the other counting (`learn.cost_unknown`
  stays). The ledger and the learning no longer import each other. Behaviour unchanged (#1589).
