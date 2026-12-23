- When another AI takes over a job (after a crash, or because a quota is used up), Antigravity's two quotas (Gemini models;
  Claude and GPT models) are now looked at one by one. A model whose own quota is used up is left out and the next one that
  is at least as able goes on; when none is left, the reason names the model and its quota. Before, one quota with room was
  enough and the job could be handed to the model that had none (#1675). The reason that is kept is now also that of the
  quota the chosen model uses. Nothing changes for tools with one quota, or with `quota.routing` or
  `routing.require_ready` off. Not covered yet: a job started on Antigravity by name; the time between a quota stop
  there and the next reading, when the whole tool still counts as used up; a tier set to `default` (the account's own model),
  which still counts as Claude/GPT when the tool as a whole is looked at; and the model put in for one the account lacks, when
  the job's difficulty had picked that one.
