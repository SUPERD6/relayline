- `gpt-6.3-astra` also has `low`, `medium` and `high` in the routing table, not only `xhigh` and `max`: where
  `security.allowed_models` leaves only this model for Codex, a small task now gets less effort instead of `xhigh`.
  Unmeasured guesses; without such a list automatic picks are as before. `ccx run --model gpt-6.3-astra --effort medium`
  can now climb to the next effort, as other models do (`--no-escalate` still stops that).
