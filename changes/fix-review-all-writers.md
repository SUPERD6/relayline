- Independent reviews exclude every vendor that contributed to the patch, including across handovers, resumes and
  automatic fixes (#1475). Plain, confirming and test reviews use each attempt's recorded vendor even if a provider
  alias changes. A verified return to the review base clears earlier writers for later rounds. A preserved timestamp
  on an untracked file, hidden Git edits or content left only in the index or a commit cannot clear a writer.
  Resumes keep possible writers when a past handover or reset lacks evidence of a content check, even with
  a complete snapshot. Failed launches and verified no-ops stay excluded. Cross-vendor handovers recheck file
  contents with a fresh temporary Git index, including in direct local submodules.
  This catches same-size edits with restored timestamps. An inconclusive check keeps possible writers.
  Submodule checks include ignored files at the tracked path even if Git is configured to look elsewhere.
  Saved summaries after a reset still exclude known vendors when earlier attempts are missing. Interrupted attempts
  keep known vendors even if the agent name is missing or the records disagree. Same-vendor reviews, incomplete
  histories and unidentified reviewers give `independent: false`. Receipts and merge previews report both a
  same-vendor fallback and an incomplete history when both apply. When another reviewer answers, `by` identifies
  that reviewer and `requested_by` retains the request. Usage or tool events can identify a possible writer
  even without a launch time, including a check that took zero seconds. A failed attempt cannot establish
  who returned a successful answer even when the old record lacks a status flag. Test reviews
  report known overlap alongside incomplete author records and stop with `unknown`
  if ccx cannot establish their independence.
