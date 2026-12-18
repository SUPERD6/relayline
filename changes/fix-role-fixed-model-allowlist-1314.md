- Fix: a role that names the model and leaves the effort on `auto` (`codex:<model>:auto`) is no longer refused as a
  whole when `security.allowed_models` lists only that model (#1314). The lookup that sizes the effort for a role's
  fixed model is not limited by the list; the list is still checked for the fixed model itself, so a fixed model
  that is not listed is still refused before anything starts.
