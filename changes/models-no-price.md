- `ccx models use` with a new model whose price is not known yet: the cap on what a sub-agent's own sub-agents spend
  counts with the old model's price instead of $0, `ccx verify --builtin` learns no cost instead of $0, and a tool paid
  per token is refused, also at the start of a run, when the routing table in use is too old to say so. The new one of a held-back model is held back
  too, a replaced name of your own still finds its tool, and the quota probe goes back to the old model when the account
  does not have the new one. `dsh` can have prices of its own: `[pay_per_token.dsh] prices."<model>"` (#1696).
