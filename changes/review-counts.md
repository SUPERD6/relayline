- One rule decides everywhere whether a review counts as passed (`assessment.review_shown`, `review_word`). After a pass
  that does not count (not independent, or it lists problems, is incomplete or in doubt), the packet for the next AI,
  the hint of a stopped run, a preset's receipt and its docs stage, `ccx_show` and the pages no longer say a plain
  "pass" but why it does not count. The review step of a run is drawn as not done when its review is not independent.
  Refs #1796.
- `ccx way --preset` and the planner's acceptance in `ccx way` mark a review by the builder's own company as not
  independent, like any other review. Without the mark it counted as a real one, up to the headline `DONE`.
- `ccx q done` with several pieces at once no longer takes such a review as the evidence of a piece: it asks for a
  `--note` of yours that names it, as it does for a piece without a check or review.
- A reviewer you wrote in `[review] by` or `also` that cannot be asked is no longer passed over without a word: the
  receipt's `review.passed_over`, now in `ccx_show` too, and a line on stderr name it and say why (a provider, which
  can be given work but cannot review; no such tool; not installed; of the company that did the work; costs money per
  token; not in `security.allowed_models`). The next one still reviews. One not written as `agent:model:effort` used to
  end the review as `not-run`; now it is passed over the same way. Fixes #1791.
