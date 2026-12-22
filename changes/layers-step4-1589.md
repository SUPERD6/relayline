- Internal: seven wrong-way imports are gone, behaviour unchanged. Which AI tools may be given work (`auto_pool`,
  `installed_agents`, `provider_agents` and the like) moved from `commands.common` to `ccx/pickable.py`; finding the fix
  round after a review from `commands.records` to `ccx/fixrounds.py`; reading another process's claim on a session from
  `commands.common` to `ccx/sessionguard.py`, next to the hold on it; and `plan.resolve_role` is always given the
  function that picks a model, as every caller already did. Reading which models run in place of the shipped ones moved
  from `ccx/modeltable.py` to the new `ccx/modelswaps.py`, which `config` uses (#1589).
