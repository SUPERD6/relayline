- With `security.allowed_models` set, a vendor whose cheapest (T1) model is not on the list no longer drops out of the
  independent reviews without a word: it reviews with the cheapest of its listed models that task-routing knows. Before,
  a list with only `gpt-6.3-astra` for Codex meant that Codex never reviewed Claude's work unless `[review] by` named
  it. Which runs are reviewed does not change; those reviews now do run, on `gpt-6.3-astra` at `xhigh`, and use Codex
  quota (`review.weak`, `review.weak_daily` limit the small ones).
- A reviewer whose quota is nearly used up is asked after the ones with room (unless `[review] by` names it), and one
  whose quota is used up or that is logged out after everyone else; the receipt's `review.put_last` says who and why.
  Only what `ccx agents --now` already knows is read, nobody is asked. With nobody else there it is still tried, and
  when it refuses the review is `not-run`, as before.
