- **A very small task turned back because of `--project` or `--autonomy` now says so** (#1662). A person who names the
  AI (`--to`) gets even a very small task delegated by a plain `ccx run`, but not with one of these, unless the model,
  the provider or a tier above T0 is named too: it counts as a manager's dispatch, which keeps small work as a lead does. The
  code has done so since #172, but README promised the exception without that limit and the refusal gave no reason.
  What runs is unchanged.
