- `gpt-6.3-astra` also has `low`, `medium` and `high` in the routing table, not only `xhigh` and `max`: where
  `security.allowed_models` leaves only this model for Codex (or it is the only one the account has), a small task now
  gets less effort instead of `xhigh`. Unmeasured guesses: with other Codex models there, no automatic pick takes one
  of the three before an outcome of a run with a difficulty is recorded on it. `ccx run --model gpt-6.3-astra` that
  fails its check now tries again with more effort on the same model (`--no-escalate` still stops that), and when the
  account cannot use the model, what runs instead goes by the effort that was asked, no longer always by `xhigh`. ccx
  never picks one of the three for a review or for work at `--risk critical`: those stay at `xhigh` or more. As for
  every model, a run picked at `low` starts lean, without most of your own Codex settings. A lead on one of the three
  efforts now gets the do-it-yourself comparison too.
