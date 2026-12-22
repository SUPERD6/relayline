- `gpt-6.3-astra` also has `low`, `medium` and `high` in the routing table, not only `xhigh` and `max`: where
  `security.allowed_models` leaves only this model for Codex (or it is the only one the account has), a small task now
  gets less effort instead of `xhigh`. Unmeasured guesses: with other Codex models there, no automatic pick takes one
  of the three before an outcome of a run with a difficulty is recorded on it. `ccx run --model gpt-6.3-astra` that
  fails its check now tries again with more effort on the same model (`--no-escalate` still stops that), and when the
  account cannot use the model, what runs instead goes by the effort that was asked, no longer always by `xhigh`. A
  review and work at `--risk critical` never run on one of the three, however ccx got to the model (a tier, a pick, a
  replacement, a climb): they get `xhigh`, unless the effort is named for them (`--effort`, a role, `--reviewer` with
  an effort, `[review] by` or `also`, a preset); one that `[review]` names for a model `ccx models use` has replaced
  does not count. `ccx task resume` keeps the risk of the run it goes on for, so its work is reviewed as that was.
  With only this model on the list, a review of Claude's work by Codex still needs `[review] by` to name it. As for
  every model, a run picked at `low` starts lean, without most of your own Codex settings. A lead on one of the three
  efforts now gets the do-it-yourself comparison too.
