- A run that finished (`ok`) but had a `ccx stop` requested near its end now says so in the receipt: the `hint` and the
  `Next:` line of `ccx run` carry one sentence (a stop was requested near the end; the review and the fix round were
  skipped, or the review had already said X). `ok`, `kind`, `state`, the exit code and the headline are unchanged. When
  `ccx stop` ends a run `user_stopped` after a passed check, its answer adds `why` with the receipt's "look at the result
  first" sentence before `resume`; `resume` stays (#867). Nothing was removed.
