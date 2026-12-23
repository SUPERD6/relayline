- With `security.allowed_models` set, a vendor whose cheapest (T1) model is not on the list no longer drops out of the
  independent reviews without a word: it reviews with the cheapest of its listed models that task-routing knows (with
  none, the receipt's `review.passed_over` says so, and `[review] by` can name one). Before, a list with only
  `gpt-6.3-astra` for Codex meant that Codex never reviewed Claude's work unless `[review] by` named it. Which runs
  are due for a review does not change; those reviews now do run, on `gpt-6.3-astra` at `xhigh`, and use Codex quota.
  `review.weak` and `review.weak_daily` limit the small ones, but not the review of work whose check ran only tests
  the sub-agent wrote (`escalate.on_self_checked = "off"` stops that one), and `weak_daily` not the one of work that
  edited existing tests.
- The fresh session of the same vendor that looks at a change when no other vendor can (never called independent) uses a
  listed model in the same way, and the receipt names the list when there is none.
- `ccx run --reviewer codex` finds a listed model in the same way, and without an effort it never takes one of the
  guessed low ones of `gpt-6.3-astra`.
- `[review] mode = "tests"` with every candidate outside the list: the receipt names the list, and its assessment is
  `review: unknown` (it was `missing`), so work that depends on this one waits for a person.
- A reviewer close to its quota limit is asked after the ones with room (unless `[review] by` names it or
  `quota.routing` is off), and one whose quota is used up or that is logged out after everyone else. The receipt's
  `review.passed_over` says who was put behind or left out, and why. Only the readings already on disk are
  used (those of `ccx agents --now`), nobody is asked. With nobody else there it is
  still tried, and when it refuses the review is `not-run`, as before. A test reviewer named in `review.tests_model` is
  asked as named, whatever its quota.
