- An attempt that ended without its final usage line now carries what its own sub-agents used, as a normal end and a stop
  by `--max-usd` do: one ended by its time limit, by its sub-agents' cap (`--budget`, `[subagents] max_usd`), by
  `ccx stop`, one that disappeared, one that ran out of quota on the way (Claude), and one whose ccx was killed (counted
  when the run is closed). Before, its cost, the ledger row and the budget sums left them out and nothing said so. A resume does not count them again. When a
  sub-agent's usage cannot be read, the attempt is marked as a lower bound (`usage_partial`, `subagents_unread`) and its
  cost is unknown (#1734).
- Claude Code that printed a result, went on, and then ended in one of these ways is booked with all its turns, not only
  the first; the agents of its workflows are counted with its other sub-agents (#1734).
