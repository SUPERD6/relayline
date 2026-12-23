- When another AI takes over a job (after a crash, or because a quota is used up), Antigravity's two quotas (Gemini models;
  Claude and GPT models) are now looked at one by one. A model whose own quota is used up is left out and the next one that
  is at least as able goes on; when none is left, the reason names the model and its quota. Before, one quota with room was
  enough and the job could be handed to the model that had none (#1675). The reason that is kept is now also that of the
  quota the chosen model uses. Nothing changes for tools with one quota, or with `quota.routing = false`. A job that is
  started on Antigravity by name is not covered yet.
