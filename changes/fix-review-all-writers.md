- Independent reviews exclude every vendor that contributed to the patch, including across handovers, resumes and
  automatic fixes (#1475). Plain, confirming and test reviews use each attempt's recorded vendor even if a provider
  alias changes. A verified return to the review base clears earlier writers for later rounds. A preserved timestamp
  on an untracked file, hidden Git edits or content left only in the index or a commit cannot clear a writer.
  Resumes keep possible earlier writers when an old handover lacks its starting commit or base. Cross-vendor
  handovers recheck file contents with a fresh temporary Git index, including in direct local submodules.
  This catches same-size edits with restored timestamps. An inconclusive check keeps possible writers.
  Submodule checks include ignored files at the tracked path even if Git is configured to look elsewhere.
  Saved summaries after a reset still exclude known vendors when earlier attempts are missing. Interrupted attempts
  keep known vendors even if the agent name is missing or the records disagree. Same-vendor reviews, incomplete
  histories and unidentified reviewers give `independent: false`. Receipts report both a same-vendor fallback and an
  incomplete history when both apply. Test reviews check all contributors to the tests and stop with `unknown`
  if ccx cannot establish their independence.
